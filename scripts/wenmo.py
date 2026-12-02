#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wenmo.py — 文墨天机风格命盘文本导出器（V4 数据层）

把 iztro_py 排盘对象渲染成文墨天机风格的纯文本命盘树，作为 AI 分析
prompt 的主数据段（替代 JSON + 格局解读，见 pp 后端需求 B4）：
  1. 基本信息：性别/经度/钟表/真太阳时/农历/节气四柱/非节气四柱/五行局/
     身主/命主/子年斗君/身宫
  2. 命盘十二宫：主星辅星小星（亮度+生年四化+离心↓/向心↑自化标记）、
     四组神煞（岁前/将前/十二长生/太岁煞禄）、大限/小限/流年岁数表
  3. 大限流年信息：12 大限全表（起止年份/大限四化/逐年流年命宫干支+流年四化）

数据来源：iztro_py 排盘对象 + 天干四化表推导 + 天文公式（节气/真太阳时/斗君）。
无第三方依赖，仅 math。

已用文墨天机 2.5.26 实测样本（1988-8-27 19:30 女）逐宫比对验证。
"""
import math

STEMS = '甲乙丙丁戊己庚辛壬癸'
BRANCHES = '子丑寅卯辰巳午未申酉戌亥'
BRANCH_IDX = {b: i for i, b in enumerate(BRANCHES)}

# iztro raw 干支 → 中文
RAW_STEM = {
    'jiaHeavenly': '甲', 'yiHeavenly': '乙', 'bingHeavenly': '丙', 'dingHeavenly': '丁',
    'wuHeavenly': '戊', 'jiHeavenly': '己', 'gengHeavenly': '庚', 'xinHeavenly': '辛',
    'renHeavenly': '壬', 'guiHeavenly': '癸',
}
RAW_BRANCH = {
    'ziEarthly': '子', 'chouEarthly': '丑', 'yinEarthly': '寅', 'maoEarthly': '卯',
    'chenEarthly': '辰', 'siEarthly': '巳', 'wuEarthly': '午', 'weiEarthly': '未',
    'shenEarthly': '申', 'youEarthly': '酉', 'xuEarthly': '戌', 'haiEarthly': '亥',
}

# 天干四化表: 天干 -> (禄, 权, 科, 忌)
MUTAGEN_TABLE = {
    '甲': ('廉贞', '破军', '武曲', '太阳'),
    '乙': ('天机', '天梁', '紫微', '太阴'),
    '丙': ('天同', '天机', '文昌', '廉贞'),
    '丁': ('太阴', '天同', '天机', '巨门'),
    '戊': ('贪狼', '太阴', '右弼', '天机'),
    '己': ('武曲', '贪狼', '天梁', '文曲'),
    '庚': ('太阳', '武曲', '太阴', '天同'),
    '辛': ('巨门', '太阳', '文曲', '文昌'),
    '壬': ('天梁', '紫微', '左辅', '武曲'),
    '癸': ('破军', '巨门', '太阴', '贪狼'),
}
MUT_KINDS = ('禄', '权', '科', '忌')

# 五虎遁：年干 -> 正月(寅)天干序号
WUHU_FIRST = {'甲': 2, '己': 2, '乙': 4, '庚': 4, '丙': 6, '辛': 6,
              '丁': 8, '壬': 8, '戊': 0, '癸': 0}

# 命主 / 身主 raw → 中文（后缀有 Min/Maj 两种，按星名主体翻译）
STAR_BASE_CN = {
    'tanlang': '贪狼', 'jumen': '巨门', 'lucun': '禄存', 'wenqu': '文曲',
    'lianzhen': '廉贞', 'wuqu': '武曲', 'pojun': '破军', 'huoxing': '火星',
    'tianxiang': '天相', 'tianliang': '天梁', 'tiantong': '天同',
    'wenchang': '文昌', 'tianji': '天机', 'lingxing': '铃星', 'tianfu': '天府',
}


def translate_star_raw(raw):
    """iztro 星曜 raw 名 → 中文（剥 Min/Maj 后缀查表，查不到原样返回）"""
    raw = str(raw)
    for suf in ('Maj', 'Min'):
        if raw.endswith(suf):
            return STAR_BASE_CN.get(raw[:-len(suf)], raw)
    return STAR_BASE_CN.get(raw, raw)

# 节气（月线）目标太阳黄经度数与近似日期（搜索窗口用）
TERMS = [('小寒', 285, 1, 6), ('立春', 315, 2, 4), ('惊蛰', 345, 3, 6),
         ('清明', 15, 4, 5), ('立夏', 45, 5, 6), ('芒种', 75, 6, 6),
         ('小暑', 105, 7, 7), ('立秋', 135, 8, 8), ('白露', 165, 9, 8),
         ('寒露', 195, 10, 8), ('立冬', 225, 11, 7), ('大雪', 255, 12, 7)]
TERM_MONTH_BRANCH = {'立春': '寅', '惊蛰': '卯', '清明': '辰', '立夏': '巳', '芒种': '午',
                     '小暑': '未', '立秋': '申', '白露': '酉', '寒露': '戌', '立冬': '亥',
                     '大雪': '子', '小寒': '丑'}
# 岁前十二神 iztro 命名 → 通行命名
SUIQIAN_ALIAS = {'大耗': '岁破'}
JIANGQIAN_ALIAS = {'将星': '將星'}
# 博士十二神 iztro 命名 → 通行命名
BOSHI_ALIAS = {'官府': '官符'}
# 截路空亡对 → 文墨命名（截空=正，副截=副）
ADJ_ALIAS = {'截路': '截空', '空亡': '副截'}

# 年支系杂曜公式（iztro 缺失，按安星诀补齐）
def _jie_sha_pos(yb):
    """劫煞：三合局绝位（申子辰→巳 巳酉丑→寅 寅午戌→亥 亥卯未→申）"""
    if yb % 4 == 0:
        return 5        # 申子辰
    if yb % 4 == 1:
        return 2        # 巳酉丑
    if yb % 4 == 2:
        return 11       # 寅午戌
    return 8            # 亥卯未


def _da_hao_pos(yb):
    """大耗：阳支+7 / 阴支+5（岁破位前后一位）"""
    return (yb + 7) % 12 if yb % 2 == 0 else (yb + 5) % 12


def _long_de_pos(yb):
    """龙德：岁支+7"""
    return (yb + 7) % 12


def _xun_kong_pair(stem_idx, branch_idx):
    """年旬空亡两位（甲子旬空戌亥…）：旬首支 = 支-干 (mod 12)"""
    xunshou = (branch_idx - stem_idx) % 12
    return (xunshou + 10) % 12, (xunshou + 11) % 12

CN_DIGITS = '零一二三四五六七八九'


# ---------------------------------------------------------------- 历法工具
def _jd(y, m, d, hh=0.0):
    """Meeus 儒略日（格里历）"""
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5 + hh / 24.0


def _sun_lambda(jd_ut):
    """低精度太阳视黄经（度），误差 ~0.01°（约 ±15 分钟），足够定节气日期"""
    T = jd_ut - 2451545.0
    L = (280.460 + 0.9856474 * T) % 360.0
    g = math.radians((357.528 + 0.9856003 * T) % 360.0)
    return (L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360.0


def _angdiff(a, b):
    return ((a - b + 180.0) % 360.0) - 180.0


def term_jd(year, name):
    """某年某节气的精确时刻（北京时钟面儒略日框架）"""
    for nm, lon, m0, d0 in TERMS:
        if nm == name:
            break
    else:
        raise ValueError(name)
    target = lon % 360.0
    jd0 = _jd(year, m0, d0, 12.0)
    f = lambda t: _angdiff(_sun_lambda(t - 8.0 / 24.0), target)
    t0, t1 = jd0 - 3.0, jd0 + 3.0
    n = int((t1 - t0) * 24)
    for i in range(n):
        a0 = t0 + i / 24.0
        a1 = a0 + 1.0 / 24.0
        f0, f1 = f(a0), f(a1)
        if f0 < 0.0 <= f1:
            frac = -f0 / (f1 - f0) if f1 != f0 else 0.5
            return a0 + frac / 24.0
    return jd0  # 理论不可达，兜底


def gz_of_year(y):
    """公历年 → 干支（甲子=1 周期），(Y-4)%60 序号"""
    return STEMS[(y - 4) % 10] + BRANCHES[(y - 4) % 12]


def _jd_to_civil(jd):
    """北京钟面儒略日 → 公历日期三元组"""
    z = math.floor(jd + 0.5)
    if z >= 2299161:
        alpha = int((z - 1867216.25) / 36524.25)
        a = z + 1 + alpha - alpha // 4
    else:
        a = z
    b = a + 1524
    c = int((b - 122.1) / 365.25)
    d = int(365.25 * c)
    e = int((b - d) / 30.6001)
    day = b - d - int(30.6001 * e)
    month = e - 1 if e < 14 else e - 13
    year = c - 4716 if month > 2 else c - 4715
    return year, month, day


def month_pillar(year_stem, month_branch):
    """五虎遁：年干 + 月支 → 月柱"""
    first = WUHU_FIRST[year_stem]
    idx = (first + BRANCH_IDX[month_branch] - 2) % 10
    return STEMS[idx] + month_branch


def solar_ym_pillars(y, m, d, hh, mi):
    """节气四柱的年柱与月柱（立春换年、节换月）"""
    jd_birth = _jd(y, m, d, hh + mi / 60.0)
    best_jd, best_name = -1.0, None
    for yy in (y - 1, y):
        for name, _lon, _m0, _d0 in TERMS:
            tj = term_jd(yy, name)
            if tj <= jd_birth and tj > best_jd:
                best_jd, best_name = tj, name
    lichun = term_jd(y, '立春')
    gz_year = gz_of_year(y if jd_birth >= lichun else y - 1)
    month_branch = TERM_MONTH_BRANCH[best_name]
    return gz_year, month_pillar(gz_year[0], month_branch)


def eot_minutes(jd_beijing):
    """均时差（分钟）：真太阳时 = 平太阳时 + EoT"""
    jd_ut = jd_beijing - 8.0 / 24.0
    lam = math.radians(_sun_lambda(jd_ut))
    eps = math.radians(23.439)
    alpha = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360.0
    Lmean = (280.460 + 0.9856474 * (jd_ut - 2451545.0)) % 360.0
    diff = ((Lmean - alpha + 180.0) % 360.0) - 180.0
    return diff * 4.0


# ---------------------------------------------------------------- 斗君
def doujun_branch_idx(lunar_month, hour_branch_idx):
    """子年斗君：子年正月起子宫(0)逆数至生月，该宫起子时顺数至生时"""
    pos = (0 - (lunar_month - 1)) % 12
    return (pos + hour_branch_idx) % 12


# ---------------------------------------------------------------- 辅助
def _parse_cn_year(s):
    """'一九八八' → 1988"""
    n = 0
    for ch in s:
        if ch in '零一二三四五六七八九':
            n = n * 10 + CN_DIGITS.index(ch)
        elif ch.isdigit():
            n = n * 10 + int(ch)
    return n


def _hour_clock(hour_index, minute):
    """时辰索引 → (钟表小时, 钟) ；minute 为 None 时返回窗口起点"""
    if hour_index == 0:
        start = 0
    elif hour_index == 12:
        start = 23
    else:
        start = 2 * hour_index - 1
    return start, (minute if minute is not None else 30)


def _fmt_hm(total_min):
    total_min %= 1440
    return f'{int(total_min) // 60:02d}:{int(total_min) % 60:02d}'


def _star_markers(star_name, palace, opposite, birth_stem):
    """星曜四化标记: [生年X] [↓X] [↑X]"""
    marks = []
    if birth_stem:
        for k, s in enumerate(MUTAGEN_TABLE[birth_stem]):
            if s == star_name:
                marks.append(f'[生年{MUT_KINDS[k]}]')
    for k, s in enumerate(MUTAGEN_TABLE[palace]):
        if s == star_name:
            marks.append(f'[↓{MUT_KINDS[k]}]')
    for k, s in enumerate(MUTAGEN_TABLE[opposite]):
        if s == star_name:
            marks.append(f'[↑{MUT_KINDS[k]}]')
    return ''.join(marks)


def _palace_key(palace):
    return RAW_BRANCH.get(palace.earthly_branch, '?'), RAW_STEM.get(palace.heavenly_stem, '?')


# ---------------------------------------------------------------- 主构建
def build_wenmo_text(chart_obj, birth_year, birth_month, birth_day,
                     hour_index, minute=None, gender='男', longitude=None,
                     target_year=None):
    """渲染文墨风格命盘树文本"""
    palaces = chart_obj.palaces
    cn_year_gz = gz_of_year(birth_year)
    clock_h, clock_m = _hour_clock(hour_index, minute)
    hour_branch_idx = hour_index % 12
    hour_name = BRANCHES[hour_branch_idx]
    lon = 120.0 if longitude is None else float(longitude)

    # ---- 农历信息（iztro 直接给出 '一九八八年七月十六'）
    lunar_raw = str(getattr(chart_obj, 'lunar_date', '') or '')
    lunar_year_num, lunar_rest = birth_year, ''
    if '年' in lunar_raw:
        a, b = lunar_raw.split('年', 1)
        lunar_year_num = _parse_cn_year(a) or birth_year
        lunar_rest = b
    lunar_gz = gz_of_year(lunar_year_num)
    lunar_month = 1
    for i, ch in enumerate(BRANCHES):  # 占位防错
        break
    _mn = ''
    for ch in lunar_rest:
        if ch == '闰':
            continue
        if ch in CN_DIGITS and ch != '零':
            _mn += ch
        elif ch == '十':
            _mn += ch
        elif ch in ('冬', '腊'):
            _mn += ch
        else:
            break
    # 中文月份数字 → 数值
    CN_MONTH = {'正': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6,
                '七': 7, '八': 8, '九': 9, '十': 10, '冬': 11, '腊': 12}
    lm = 0
    if _mn.startswith('十') and len(_mn) > 1:
        lm = 10 + CN_MONTH.get(_mn[1], 0)
    elif _mn.startswith('冬'):
        lm = 11
    elif _mn.startswith('腊'):
        lm = 12
    else:
        lm = CN_MONTH.get(_mn[:1], 1)
    lunar_month = lm or 1

    # ---- 四柱（iztro chinese_date 提供日/时柱，年/月柱按两种口径分别推）
    pillars_raw = str(getattr(chart_obj, 'chinese_date', '') or '').split()
    day_pillar = pillars_raw[2] if len(pillars_raw) >= 4 else ''
    hour_pillar = pillars_raw[3] if len(pillars_raw) >= 4 else ''
    jieqi_year, jieqi_month = solar_ym_pillars(
        birth_year, birth_month, birth_day, clock_h, clock_m)
    lunar_month_branch = BRANCHES[(lunar_month + 1) % 12]
    nonjieqi_year = lunar_gz
    nonjieqi_month = month_pillar(lunar_gz[0], lunar_month_branch)

    # ---- 真太阳时
    eot = eot_minutes(_jd(birth_year, birth_month, birth_day, 0)
                      + (clock_h + clock_m / 60.0) / 24.0)
    if minute is not None:
        true_min = clock_h * 60 + clock_m + eot + (lon - 120.0) * 4.0
        true_solar = f'{birth_year}-{birth_month}-{birth_day} {_fmt_hm(true_min)}'
        clock_line = f'{birth_year}-{birth_month}-{birth_day} {clock_h:02d}:{clock_m:02d}'
    else:
        true_solar = f'{birth_year}-{birth_month}-{birth_day} {hour_name}时(缺出生分钟)'
        clock_line = f'{birth_year}-{birth_month}-{birth_day} {hour_name}时'

    # ---- 斗君 / 身宫
    doujun = BRANCHES[doujun_branch_idx(lunar_month, hour_branch_idx)]
    body_branch = RAW_BRANCH.get(getattr(chart_obj, 'earthly_branch_of_body_palace', ''), '?')

    # ---- 命主 / 身主
    soul_cn = translate_star_raw(getattr(chart_obj, 'soul', ''))
    body_cn = translate_star_raw(getattr(chart_obj, 'body', ''))

    # ---- 宫干 / 对宫干 / 生年干 预取
    p_gz = []          # 每宫 (支idx, 干, 支)
    for p in palaces:
        stem = p.translate_heavenly_stem()
        br = p.translate_earthly_branch()
        p_gz.append((BRANCH_IDX[br], stem, br))
    birth_stem = cn_year_gz[0]
    # 年支系杂曜（iztro 缺失，公式补齐）
    yb = (birth_year - 4) % 12
    jie_pos = _jie_sha_pos(yb)
    dahao_pos = _da_hao_pos(yb)
    longde_pos = _long_de_pos(yb)
    xk0, xk1 = _xun_kong_pair(STEMS.index(birth_stem), yb)
    xk_iztro = None
    for pp in palaces:
        for st in pp.adjective_stars:
            if st.translate_name() == '旬空':
                xk_iztro = BRANCH_IDX[pp.translate_earthly_branch()]
                break
        if xk_iztro is not None:
            break
    fu_xun_pos = (xk0 + xk1 - xk_iztro) % 12 if xk_iztro is not None else None

    def marker_ctx(pidx):
        opp = (pidx + 6) % 12
        return p_gz[pidx][1], p_gz[opp][1]

    def star_line(pidx, stars):
        palace_stem, opp_stem = marker_ctx(pidx)
        parts = []
        for st in stars:
            name = st.translate_name()
            b = getattr(st, 'brightness', None)
            s = f'{name}[{b}]' if b else name
            s += _star_markers(name, palace_stem, opp_stem, birth_stem)
            parts.append(s)
        return ','.join(parts) if parts else '无'

    # ---- 今日虚岁（限流叠宫判定）
    if target_year is None:
        import datetime
        target_year = datetime.date.today().year
    today_age = target_year - birth_year + 1
    cur_decadal_idx = None
    cur_yearly_idx = None
    for i, p in enumerate(palaces):
        rng = getattr(p.decadal, 'range', None)
        if rng and rng[0] <= today_age <= rng[1]:
            cur_decadal_idx = i
        if p_gz[i][0] == (target_year - 4) % 12:
            cur_yearly_idx = i

    L = []
    L.append('紫微斗数命盘')
    L.append('│')
    L.append('├符号定义')
    L.append('│ ├(↓:离心自化)')
    L.append('│ ├(↑:向心自化，从对宫化入)')
    L.append('│ └([生年X]: 生年四化)')
    L.append('│')
    L.append('├基本信息')
    L.append('│ │')
    L.append(f'│ ├性别 : {gender}')
    L.append(f'│ ├地理经度 : {lon:.3f}')
    L.append(f'│ ├钟表时间 : {clock_line}')
    L.append(f'│ ├真太阳时 : {true_solar}')
    L.append(f'│ ├农历时间 : {lunar_gz}年{lunar_rest}日{hour_name}时')
    L.append(f'│ ├节气四柱 : {jieqi_year} {jieqi_month} {day_pillar} {hour_pillar}')
    L.append(f'│ ├非节气四柱 : {nonjieqi_year} {nonjieqi_month} {day_pillar} {hour_pillar}')
    fec = str(getattr(chart_obj, 'five_elements_class', ''))
    if '局' not in fec:  # 枚举兜底
        _FEC_CN = {'WATER_2': '水二局', 'WOOD_3': '木三局', 'METAL_4': '金四局',
                   'EARTH_5': '土五局', 'FIRE_6': '火六局'}
        for k, v in _FEC_CN.items():
            if k.lower() in fec.lower():
                fec = v
                break
    L.append(f'│ ├五行局数 : {fec}')
    L.append('│ ├命盘类型 : 三合盘(天盘)')
    L.append(f'│ └身主:{body_cn}; 命主:{soul_cn}; 子年斗君:{doujun}; 身宫:{body_branch}')

    # ================= 命盘十二宫 =================
    L.append('│')
    L.append('├命盘十二宫')
    L.append('│ │ ')
    # 按地支顺序: 子丑寅卯辰巳午未申酉戌亥 → iztro 索引 10,11,0..9
    order = [10, 11, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    for oi, pidx in enumerate(order):
        p = palaces[pidx]
        name = p.translate_name()
        if name == '命宫':
            name = '命  宫'
        stem, br = p_gz[pidx][1], p_gz[pidx][2]
        head = f'│ ├{name}[{stem}{br}]'
        if getattr(p, 'is_body_palace', False):
            head += '[身宫]'
        if getattr(p, 'is_original_palace', False):
            head += '[来因]'
        last = (oi == len(order) - 1)
        if last:
            head = head.replace('│ ├', '│ └', 1)
        L.append(head)
        pre = '│ │' if last else '│ │'
        # 主星 / 辅星 / 小星
        L.append(f'{pre} ├主星 : {star_line(pidx, p.major_stars)}')
        L.append(f'{pre} ├辅星 : {star_line(pidx, p.minor_stars)}')
        adj = []
        for st in p.adjective_stars:
            nm = st.translate_name()
            adj.append(ADJ_ALIAS.get(nm, nm))
        pb = p_gz[pidx][0]
        if fu_xun_pos is not None and pb == fu_xun_pos:
            adj.append('副旬')
        if pb == jie_pos:
            adj.append('劫煞')
        if pb == dahao_pos:
            adj.append('大耗')
        if pb == longde_pos:
            adj.append('龙德')
        L.append(f'{pre} ├小星 : {",".join(adj) if adj else "无"}')
        # 神煞
        L.append(f'{pre} ├神煞')
        L.append(f'{pre} │ ├岁前星 : {SUIQIAN_ALIAS.get(p.suiqian12, p.suiqian12)}')
        L.append(f'{pre} │ ├将前星 : {JIANGQIAN_ALIAS.get(p.jiangqian12, p.jiangqian12)}')
        L.append(f'{pre} │ ├十二长生 : {p.changsheng12}')
        L.append(f'{pre} │ └太岁煞禄 : {BOSHI_ALIAS.get(p.boshi12, p.boshi12)}')
        # 大限 / 小限 / 流年
        rng = getattr(p.decadal, 'range', (0, 0))
        L.append(f'{pre} ├大限 : {rng[0]}~{rng[1]}虚岁')
        ages = list(p.ages or [])
        L.append(f'{pre} ├小限 : {",".join(str(a) for a in ages[:5])}虚岁')
        liu = []
        for a in range(1, 121):
            yb = (birth_year + a - 1 - 4) % 12
            if yb == p_gz[pidx][0]:
                liu.append(a)
        L.append(f'{pre} ├流年 : {",".join(str(a) for a in liu[:5])}虚岁')
        # 限流叠宫
        overlap = ''
        if cur_decadal_idx == pidx and cur_yearly_idx == pidx:
            overlap = '大限命宫+流年命宫'
        if last:
            L.append(f'│ └ └限流叠宫 : {overlap or "无"}')
        else:
            L.append(f'{pre} └限流叠宫 : {overlap or "无"}')
        if not last:
            L.append('│ │ ')

    # ================= 大限流年信息 =================
    L.append('│')
    L.append('├大限流年信息')
    L.append('│ │')
    decadal_sorted = sorted(range(12), key=lambda i: palaces[i].decadal.range[0])
    for di, pidx in enumerate(decadal_sorted):
        p = palaces[pidx]
        rng = p.decadal.range
        stem, br = p_gz[pidx][1], p_gz[pidx][2]
        is_last_block = (di == len(decadal_sorted) - 1)
        block_head = f'│ └第{di + 1}大限[{stem}{br}]' if is_last_block else f'│ ├第{di + 1}大限[{stem}{br}]'
        L.append(block_head)
        L.append(f'│ │ ├起止年份:{birth_year + rng[0] - 1}年({rng[0]}虚岁)~{birth_year + rng[1] - 1}年({rng[1]}虚岁)')
        muts = ','.join(f'{s}{k}' for s, k in zip(MUTAGEN_TABLE[stem], MUT_KINDS))
        L.append(f'│ │ ├大限四化:{muts}')
        L.append('│ │ ├流年')
        ages = list(range(rng[0], rng[1] + 1))
        for ai, age in enumerate(ages):
            y = birth_year + age - 1
            ygz = gz_of_year(y)
            yb_idx = (y - 4) % 12
            # 流年命宫 = 流年地支所在宫
            target_pidx = next(i2 for i2 in range(12) if p_gz[i2][0] == yb_idx)
            tstem, tbr = p_gz[target_pidx][1], p_gz[target_pidx][2]
            last_year = (ai == len(ages) - 1)
            ymuts = ','.join(f'{s}{k}' for s, k in zip(MUTAGEN_TABLE[ygz[0]], MUT_KINDS))
            if is_last_block and last_year:
                L.append(f'│ │ │ ├{y}年[{ygz}]({age}虚岁)')
                L.append(f'│ │ │ │ ├命宫干支:{tstem}{tbr}')
                L.append(f'└ └ └ └流年四化:{ymuts}')
            elif last_year:
                L.append(f'│ │ │ └{y}年[{ygz}]({age}虚岁)')
                L.append(f'│ │ │ │ ├命宫干支:{tstem}{tbr}')
                L.append(f'│ │ │ └ └流年四化:{ymuts}')
            else:
                L.append(f'│ │ │ ├{y}年[{ygz}]({age}虚岁)')
                L.append(f'│ │ │ │ ├命宫干支:{tstem}{tbr}')
                L.append(f'│ │ │ │ └流年四化:{ymuts}')
        if not is_last_block:
            L.append('│ │')
    L.append('│')
    L.append('└[备注: 无]')
    return '\n'.join(L)


def build_fly_text(chart_obj):
    """宫干飞化速查（12 宫 × 四化 → 落宫），供 AI 快速定位飞星网络"""
    palaces = chart_obj.palaces
    # 星曜 → 宫位映射（主星+辅星）
    star_home = {}
    for i, p in enumerate(palaces):
        pname = p.translate_name()
        for st in list(p.major_stars) + list(p.minor_stars):
            star_home[st.translate_name()] = (i, pname, RAW_STEM.get(p.heavenly_stem, '?')
                                               + RAW_BRANCH.get(p.earthly_branch, '?'))
    lines = ['【宫干飞化速查】每宫天干四化→落宫；落在本宫即自化。']
    # 与命盘树一致的地支顺序：子丑寅卯辰巳午未申酉戌亥 → iztro 索引 10,11,0..9
    for i in [10, 11, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9]:
        p = palaces[i]
        stem = p.translate_heavenly_stem()
        br = p.translate_earthly_branch()
        name = p.translate_name()
        seg = []
        for k, s in enumerate(MUTAGEN_TABLE[stem]):
            if s in star_home:
                ti, tname, tgz = star_home[s]
                mark = '(自化)' if ti == i else ''
                seg.append(f'{s}{MUT_KINDS[k]}→{tname}[{tgz}]{mark}')
            else:
                seg.append(f'{s}{MUT_KINDS[k]}→(盘上无此星)')
        lines.append(f'{name}[{stem}{br}]{stem}干: ' + ', '.join(seg))
    return '\n'.join(lines)
