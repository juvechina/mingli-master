#!/usr/bin/env python3
"""V3 数据增强层：把一张盘的全部可用信息一次性喂给 LLM。

设计原则（对应产品目标「充分多的信息 + 大模型精准掌握」）:
  1. 兼容优先: 不改任何旧字段语义，只做增量（palace 追加字段、两个 analysis dict 内嵌新 key）
  2. 语义内嵌: 星曜含义蒸馏成紧凑标签随星输出，LLM 无需外部知识库即可精准解读
  3. 运限用原生: iztro-py 0.5.0 的 horoscope() 直接产出六层运限，废弃手搓干支推算
  4. 判据可解释: 每个格局/量化分都带 basis（依据链），LLM 可直接引用
  5. 顶层白名单友好: pp 后端 standardizeMingliOutput 只透传 7 个顶层 key，
     因此所有新数据嵌入 palaces / gezhi_analysis / time_travel_analysis 三个既有容器

新增数据:
  palace 级:
    major_stars_detail / minor_stars_detail  星名+亮度+生年四化+语义标签
    adjective_stars_full                     杂曜完整列表（palace 内原字段仍截断 5 个，保前端兼容）
    fly_mutagens                             宫干四化 → 落宫/落星（飞星网络）
    self_mutagens                            自化（宫干四化触发本宫星曜）
    deemed_mutagens                          视同自化（对宫生年四化）
    sanfang_branches / sha_count             三方四正地支与本宫三角煞星计数
    sanfang_summary                          仅命宫: 三方四正聚合（主星+四化+煞星）
  gezhi_analysis 内新增:
    patterns      多格局独立判定（严格成格/疑似分级 + 纯度 + 依据），不再 elif 兜底
    star_index    全盘星曜索引（星 → 宫/支/亮度/生年四化）
    metric_basis  量化分依据链（逐条可引用）
    quant_metrics 量化分改为逐盘动态计算（保留原 key 名，兼容前端/HTML 报告）
    summary       面向 LLM 的盘面速览（纯文本）
  time_travel_analysis 内新增:
    horoscope     原生六层运限（大限全表 + 当前行限 + 小限 + 目标流年/流月 + 运限干四化 + 流耀）
"""
from datetime import date

# 十天干四化表（与前端 zihua.js / references/four_hua_reference.md 同派别）
SIHUA_TABLE = {
    '甲': {'廉贞': '禄', '破军': '权', '武曲': '科', '太阳': '忌'},
    '乙': {'天机': '禄', '天梁': '权', '紫微': '科', '太阴': '忌'},
    '丙': {'天同': '禄', '天机': '权', '文昌': '科', '廉贞': '忌'},
    '丁': {'太阴': '禄', '天同': '权', '天机': '科', '巨门': '忌'},
    '戊': {'贪狼': '禄', '太阴': '权', '右弼': '科', '天机': '忌'},
    '己': {'武曲': '禄', '贪狼': '权', '天梁': '科', '文曲': '忌'},
    '庚': {'太阳': '禄', '武曲': '权', '太阴': '科', '天同': '忌'},
    '辛': {'巨门': '禄', '太阳': '权', '文曲': '科', '文昌': '忌'},
    '壬': {'天梁': '禄', '紫微': '权', '左辅': '科', '武曲': '忌'},
    '癸': {'破军': '禄', '巨门': '权', '太阴': '科', '贪狼': '忌'},
}

MUTAGEN_FULL = {'禄': '化禄', '权': '化权', '科': '化科', '忌': '化忌'}

ZODIAC = ['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥']

EN_BRANCH = {
    'ziEarthly': '子', 'chouEarthly': '丑', 'yinEarthly': '寅', 'maoEarthly': '卯',
    'chenEarthly': '辰', 'siEarthly': '巳', 'wuEarthly': '午', 'weiEarthly': '未',
    'shenEarthly': '申', 'youEarthly': '酉', 'xuEarthly': '戌', 'haiEarthly': '亥',
}
EN_STEM = {
    'jiaHeavenly': '甲', 'yiHeavenly': '乙', 'bingHeavenly': '丙', 'dingHeavenly': '丁',
    'wuHeavenly': '戊', 'jiHeavenly': '己', 'gengHeavenly': '庚', 'xinHeavenly': '辛',
    'renHeavenly': '壬', 'guiHeavenly': '癸',
}

# 亮度分级权重: 庙旺得利为有力, 平中性, 陷失地
BRIGHTNESS_WEIGHT = {'庙': 1.0, '旺': 0.9, '得': 0.7, '利': 0.6, '平': 0.4, '陷': -0.6}

SHA_STARS = ['擎羊', '陀罗', '火星', '铃星', '地空', '地劫']

# 十四主星紧凑语义（蒸馏自 references/stars_reference.md，供 LLM 直接引用）
MAJOR_STAR_SEMANTICS = {
    '紫微': {'archetype': '帝星·领袖', 'traits': '自尊强/统御/格局大', 'risk': '孤高好面子'},
    '天机': {'archetype': '谋士星·智慧', 'traits': '思维敏捷/善分析/多学少精', 'risk': '想太多易变卦'},
    '太阳': {'archetype': '光明星·付出', 'traits': '热情慷慨/感染力强/利他', 'risk': '过度付出爱面子'},
    '武曲': {'archetype': '财星·将星', 'traits': '务实果断/执行力强/理财', 'risk': '过刚不善表达情感'},
    '天同': {'archetype': '福星·享受', 'traits': '温和随缘/知足/亲和', 'risk': '惰性抗压偏软'},
    '廉贞': {'archetype': '囚星·原则与桃花', 'traits': '原则感强/审美/进退有度', 'risk': '钻牛角尖感情纠葛'},
    '天府': {'archetype': '库星·稳定', 'traits': '稳重包容/资源管理/安全感', 'risk': '保守守成'},
    '太阴': {'archetype': '月光星·内敛', 'traits': '细腻/情感丰富/善积蓄', 'risk': '多愁敏感'},
    '贪狼': {'archetype': '欲望星·多才', 'traits': '社交强/兴趣广/机会主义', 'risk': '欲望多元难专注'},
    '巨门': {'archetype': '暗星·口舌思辨', 'traits': '善辩论/洞察/研究精神', 'risk': '是非口舌/疑心'},
    '天相': {'archetype': '印星·辅弼', 'traits': '忠诚可靠/协调/服务性', 'risk': '被动随人'},
    '天梁': {'archetype': '荫星·原则长者', 'traits': '正直/照顾人/分析力', 'risk': '说教固执'},
    '七杀': {'archetype': '肃杀星·开创', 'traits': '魄力/冲锋/独立', 'risk': '刚烈易折/起伏大'},
    '破军': {'archetype': '破耗星·先破后立', 'traits': '变革/开拓/不守旧', 'risk': '冲动破坏/难守成'},
}

MINOR_STAR_SEMANTICS = {
    '禄存': '稳定财禄·保守护持', '擎羊': '刀刃·冲劲与刑伤', '陀罗': '拖延·磨与纠缠',
    '火星': '急火·突发冲动', '铃星': '暗火·内在焦躁', '地空': '空想·灵感与落空',
    '地劫': '劫夺·破耗与非常规', '左辅': '助力·正面向辅', '右弼': '贵人·柔性辅佐',
    '天魁': '阳贵人·长辈提携', '天钺': '阴贵人·暗贵相助', '文昌': '文书学术·条理',
    '文曲': '才艺口才·感性', '天马': '移动·奔波与机会',
}


def mutagen_cn(ch):
    return MUTAGEN_FULL.get(ch, ch)


def sanfang_branches(branch):
    """三方四正: 本宫 + 对宫 + 三合两翼"""
    i = ZODIAC.index(branch)
    return [ZODIAC[i], ZODIAC[(i + 6) % 12], ZODIAC[(i + 4) % 12], ZODIAC[(i + 8) % 12]]


def build_star_detail(name, brightness, birth_mutagen, is_major=True):
    d = {'star': name}
    if brightness:
        d['brightness'] = brightness
    if birth_mutagen:
        d['birth_mutagen'] = mutagen_cn(birth_mutagen)
    if is_major:
        sem = MAJOR_STAR_SEMANTICS.get(name)
        if sem:
            d['semantics'] = sem
    else:
        meaning = MINOR_STAR_SEMANTICS.get(name)
        if meaning:
            d['meaning'] = meaning
    return d


def triangle_stats(palaces_by_branch, branches):
    """聚合三方四正: 主星(借星优先) / 生年四化 / 煞星计数"""
    majors, mutagens, sha = [], [], 0
    for br in branches:
        pal = palaces_by_branch.get(br)
        if not pal:
            continue
        if pal.get('borrowed_major_stars'):
            majors.extend(pal['borrowed_major_stars'])
        else:
            majors.extend(pal['major_stars'])
        for m in pal.get('mutagens', []):
            mutagens.append({'star': m['star'], 'mutagen': mutagen_cn(m['mutagen']), 'palace': pal['name']})
        for s in SHA_STARS:
            if s in pal['minor_stars'] or s in pal.get('adjective_stars', []):
                sha += 1
    return majors, mutagens, sha


def palace_fly_mutagens(stem, own_branch, by_branch):
    """宫干四化 → 四化星落宫（飞星网络）；落本宫即自化"""
    table = SIHUA_TABLE.get(stem, {})
    fly, self_m = [], []
    for star, mu in table.items():
        hit = None
        for br, pal in by_branch.items():
            if star in pal['major_stars'] + pal['minor_stars']:
                hit = pal
                break
        if hit is None:
            continue
        fly.append({'star': star, 'mutagen': mutagen_cn(mu),
                    'to_palace': hit['name'], 'to_branch': hit['earthly_branch']})
        if hit['earthly_branch'] == own_branch:
            self_m.append({'star': star, 'mutagen': mutagen_cn(mu)})
    return fly, self_m


def deemed_mutagens(palace, by_branch):
    """视同自化: 对宫坐生年四化星 → 本宫视同自化"""
    dui = sanfang_branches(palace['earthly_branch'])[1]
    opp = by_branch.get(dui)
    if not opp:
        return []
    return [{'star': m['star'], 'mutagen': mutagen_cn(m['mutagen']), 'from_palace': opp['name']}
            for m in opp.get('mutagens', [])]


def evaluate_patterns_v2(palaces_by_branch, ming_palace):
    """多格局独立判定（并行判定而非 elif 兜底），按纯度降序返回。

    strict=True 表示正会成格（无借星、判据全满足）；否则为疑似/宽松成格。
    """
    ming_branch = ming_palace['earthly_branch']
    branches = sanfang_branches(ming_branch)
    majors, mutagens, sha = triangle_stats(palaces_by_branch, branches)
    mset = set(majors)
    borrowed_used = any(
        (palaces_by_branch.get(br) or {}).get('borrowed_major_stars') for br in branches
    )
    ming_stars = set(ming_palace['major_stars'])

    def judge(key, name, required, min_count, strict_extra, purity, note_ok, note_weak=''):
        matched = [s for s in required if s in mset]
        if len(matched) < min_count:
            return None
        strict = (not borrowed_used) and strict_extra
        return {
            'key': key, 'name': name,
            'matched': matched,
            'missing': [s for s in required if s not in mset],
            'in_ming_palace': sorted(ming_stars & set(matched)),
            'strict': strict,
            'borrowed_used': borrowed_used,
            'purity': round(purity if strict else purity * 0.7, 2),
            'note': note_ok if strict else (note_weak or note_ok + '（判据宽松，疑似成格）'),
        }

    patterns = []

    p = judge('SHA_PO_LANG', '杀破狼格', ['七杀', '破军', '贪狼'], 3,
              len([s for s in ['七杀', '破军', '贪狼'] if s in mset]) == 3, 1.0,
              '人生范式为脉冲式跃迁: 冷启动破局强、适合动态博弈与开创新局',
              '杀破狼三星会于三方四正，变动格局成立但纯度不足')
    if p:
        patterns.append(p)

    m_zfwx = [s for s in ['紫微', '天府', '武曲', '天相'] if s in mset]
    if len(m_zfwx) >= 2:
        ok = sha <= 2
        patterns.append({
            'key': 'ZIFU_WUXIANG', 'name': '紫府武相格',
            'matched': m_zfwx, 'missing': [s for s in ['紫微', '天府', '武曲', '天相'] if s not in mset],
            'in_ming_palace': sorted(ming_stars & set(m_zfwx)),
            'strict': len(m_zfwx) >= 3 and ok and not borrowed_used,
            'borrowed_used': borrowed_used,
            'purity': round(min(len(m_zfwx) / 4 + (0.1 if ok else -0.15), 1.0), 2),
            'note': '平台与资源整合型架构: 稳健经营、可担管理' if ok
                    else f'三方四正煞星 {sha} 颗(>2)损伤格局纯度，偏弱格「府相朝垣」',
        })

    m_jytl = [s for s in ['天机', '太阴', '天同', '天梁'] if s in mset]
    if len(m_jytl) >= 3:
        full = len(m_jytl) == 4
        patterns.append({
            'key': 'JI_YUE_TONG_LIANG', 'name': '机月同梁格',
            'matched': m_jytl, 'missing': [s for s in ['天机', '太阴', '天同', '天梁'] if s not in mset],
            'in_ming_palace': sorted(ming_stars & set(m_jytl)),
            'strict': full and not borrowed_used,
            'borrowed_used': borrowed_used,
            'purity': round(len(m_jytl) / 4 - (0.2 if borrowed_used else 0), 2),
            'note': ('机月同梁作吏人: 稳定组织内的专业/行政/技术路线，宜公教、企划、幕僚' if full and not borrowed_used
                     else f'仅会 {len(m_jytl)}/4 星' + ('且含借星，判据偏松——参考即可，不宜下强结论' if borrowed_used else '')),
        })

    if '太阳' in mset and '天梁' in mset and '文昌' in mset:
        lu = '禄存' in mset or any(m['mutagen'] == '化禄' for m in mutagens)
        patterns.append({
            'key': 'YANG_LIANG_CHANG_LU', 'name': '阳梁昌禄格',
            'matched': ['太阳', '天梁', '文昌'], 'missing': [] if lu else ['禄存/化禄'],
            'in_ming_palace': sorted(ming_stars & {'太阳', '天梁', '文昌'}),
            'strict': lu and not borrowed_used, 'borrowed_used': borrowed_used,
            'purity': 0.9 if lu else 0.55,
            'note': '考试、学术、专业证照路线: 竞争性考试与专业权威加冕' if lu
                    else '缺禄存/化禄，学术倾向明显但「昌禄」不完整',
        })

    if '巨门' in ming_stars and '太阳' in ming_stars:
        patterns.append({
            'key': 'JU_RI_TONG_GONG', 'name': '巨日同宫格',
            'matched': ['巨门', '太阳'], 'missing': [],
            'in_ming_palace': ['巨门', '太阳'],
            'strict': ming_branch in ['寅', '申'] and not borrowed_used,
            'borrowed_used': borrowed_used,
            'purity': 1.0 if ming_branch in ['寅', '申'] else 0.7,
            'note': '口才与舞台: 表达型竞争人格，寅申巨日最正',
        })

    m_fuxiang = [s for s in ['天府', '天相'] if s in mset]
    if len(m_fuxiang) == 2:
        patterns.append({
            'key': 'FUXIANG_ZHAOYUAN', 'name': '府相朝垣格',
            'matched': m_fuxiang, 'missing': [],
            'in_ming_palace': sorted(ming_stars & set(m_fuxiang)),
            'strict': not borrowed_used and sha <= 2, 'borrowed_used': borrowed_used,
            'purity': 0.8, 'note': '衣食无缺的辅弼格局: 适合管理协同与稳健发展',
        })

    m_ky = [s for s in ['天魁', '天钺'] if s in mset]
    if len(m_ky) == 2:
        patterns.append({
            'key': 'KUI_YUE', 'name': '魁钺同会格',
            'matched': m_ky, 'missing': [],
            'in_ming_palace': sorted(ming_stars & set(m_ky)),
            'strict': not borrowed_used, 'borrowed_used': borrowed_used,
            'purity': 0.7, 'note': '一生贵人缘厚、多提携助力（辅助格局，锦上添花）',
        })

    patterns.sort(key=lambda p: p['purity'], reverse=True)
    tri = {'triangle_branches': branches, 'triangle_majors': majors,
           'triangle_mutagens': mutagens, 'triangle_sha_count': sha,
           'borrowed_used': borrowed_used}
    return patterns, tri


def dynamic_metrics(patterns, tri, ming_palace):
    """量化分逐盘计算（1-5），附依据链。基准来自主格局，再按亮度/煞星/四化/命宫星性修正。"""
    agg, res, risk = 3.0, 3.0, 3.0
    basis = []
    mset = set(tri['triangle_majors'])
    sha = tri['triangle_sha_count']
    ming_stars = set(ming_palace['major_stars'])

    primary = patterns[0] if patterns else None
    if primary:
        base = {'SHA_PO_LANG': (5, 2, 5), 'ZIFU_WUXIANG': (2, 5, 2),
                'JI_YUE_TONG_LIANG': (1, 3, 2), 'YANG_LIANG_CHANG_LU': (3, 4, 3),
                'JU_RI_TONG_GONG': (4, 3, 4), 'FUXIANG_ZHAOYUAN': (2, 4, 2),
                'KUI_YUE': (3, 3, 2)}.get(primary['key'])
        if base:
            agg, res, risk = float(base[0]), float(base[1]), float(base[2])
            basis.append(f"主格局「{primary['name']}」基准分: 胆识{base[0]} 抗压{base[1]} 风险{base[2]}"
                         + ('（正会严格成格）' if primary['strict'] else '（宽松/疑似判据 → 分数向中位收敛）'))
            if not primary['strict']:
                agg = 3 + (agg - 3) * 0.6
                res = 3 + (res - 3) * 0.6
                risk = 3 + (risk - 3) * 0.6

    # 亮度修正: 命宫主星庙旺率
    brights = [BRIGHTNESS_WEIGHT.get(s.get('brightness'), 0.4)
               for s in ming_palace.get('major_stars_detail', [])]
    if brights:
        avg = sum(brights) / len(brights)
        if avg >= 0.8:
            res += 0.5
            basis.append(f"命宫主星平均亮度 {avg:.2f}（庙旺有力）→ 抗压 +0.5")
        elif avg < 0.2:
            agg -= 0.5
            res -= 0.5
            basis.append(f"命宫主星偏陷（亮度均值 {avg:.2f}）→ 胆识/抗压 -0.5")
        else:
            basis.append(f"命宫主星亮度中性（均值 {avg:.2f}）→ 不修正")

    # 煞星修正
    if sha >= 4:
        risk = min(5, risk + 1)
        res = max(1, res - 2)
        basis.append(f"三方四正煞星 {sha} 颗（≥4）→ 风险 +1、抗压 -2")
    elif sha >= 3:
        res -= 1
        basis.append(f"三方四正煞星 {sha} 颗 → 抗压 -1")
    elif sha <= 1:
        res += 0.5
        basis.append(f"三方四正煞星仅 {sha} 颗 → 抗压 +0.5")

    # 命宫星性修正
    if ming_stars & {'七杀', '破军', '贪狼'}:
        agg += 1
        basis.append("命宫坐杀破狼系 → 胆识 +1")
    if '擎羊' in ming_palace['minor_stars'] + ming_palace.get('adjective_stars', []):
        agg += 1
        basis.append("命宫坐擎羊 → 胆识 +1")
    if ming_stars & {'天同', '天梁', '天相'}:
        agg -= 1
        basis.append("命宫坐天同/天梁/天相 → 胆识 -1")
    if '巨门' in ming_stars:
        basis.append("命宫坐巨门 → 表达/思辨型（无分值修正）")

    # 四化修正
    tri_mu = {m['mutagen'] for m in tri['triangle_mutagens']}
    if '化权' in tri_mu:
        agg += 0.5
        basis.append("三方四正见生年化权 → 胆识 +0.5")
    if '化科' in tri_mu:
        res += 0.5
        basis.append("三方四正见生年化科 → 抗压 +0.5")
    if '化忌' in tri_mu:
        res -= 0.5
        risk += 0.5
        basis.append("三方四正见生年化忌 → 抗压 -0.5、风险 +0.5")
    if '禄存' in mset:
        risk -= 0.5
        basis.append("三方四正见禄存 → 风险 -0.5")

    def clamp(v):
        return max(1, min(5, round(v)))

    return {
        'quant_metrics': {
            'decision_aggressiveness': clamp(agg),
            'fluctuation_resilience': clamp(res),
            'risk_tolerance': clamp(risk),
        },
        'metric_basis': basis,
    }


# iztro 运限 palace_names 的英文角色键 → 中文基名（调用侧按层加大限/流年/流月前缀）
PALACE_EN2CN = {
    'soulPalace': '命宫', 'bodyPalace': '身宫', 'siblingsPalace': '兄弟宫',
    'spousePalace': '夫妻宫', 'childrenPalace': '子女宫', 'wealthPalace': '财帛宫',
    'healthPalace': '疾厄宫', 'travelPalace': '迁移宫', 'surfacePalace': '迁移宫',
    'friendsPalace': '交友宫', 'careerPalace': '官禄宫', 'propertyPalace': '田宅宫',
    'spiritPalace': '福德宫', 'parentsPalace': '父母宫',
}


def _role_map(palace_names, cn_by_index, prefix=''):
    """运限重排: palace_names[i] = 第 i 宫在该运限扮演的角色 → {本命宫名: 运限角色}"""
    out = {}
    for i, en in enumerate(palace_names or []):
        role = prefix + PALACE_EN2CN.get(en, en)
        natal = cn_by_index.get(i, str(i))
        out[natal] = role
    return out


def _layer_mutagens(stem, by_branch):
    """运限宫干（大限干/流年干）四化 → 落宫"""
    table = SIHUA_TABLE.get(stem, {})
    out = []
    for star, mu in table.items():
        for br, pal in by_branch.items():
            if star in pal['major_stars'] + pal['minor_stars']:
                out.append({'star': star, 'mutagen': mutagen_cn(mu),
                            'palace': pal['name'], 'branch': br})
                break
    return out


def _liuyao_names(item):
    out = []
    for s in (getattr(item, 'stars', None) or []):
        try:
            out.append(s.translate_name())
        except Exception:
            out.append(str(s))
    return out


def _layer_info(item, label, palaces, cn_by_index, prefix=''):
    if item is None:
        return None
    branch = EN_BRANCH.get(getattr(item, 'earthly_branch', ''), getattr(item, 'earthly_branch', ''))
    stem = EN_STEM.get(getattr(item, 'heavenly_stem', ''), getattr(item, 'heavenly_stem', ''))
    pal = next((p for p in palaces if p['earthly_branch'] == branch), None)
    return {
        'layer': label,
        'palace': pal['name'] if pal else None,
        'stem_branch': stem + branch,
        'roles': _role_map(getattr(item, 'palace_names', None), cn_by_index, prefix),
        'stem_mutagens': _layer_mutagens(stem, {p['earthly_branch']: p for p in palaces}),
        'liuyao_stars': _liuyao_names(item),
    }


def build_horoscope_block(chart_obj, chart, target_year, today=None):
    """原生 horoscope 六层运限 → 结构化块（嵌入 time_travel_analysis.horoscope）"""
    today = today or date.today()
    cn_by_index = {p['index']: p['name'] for p in chart['palaces']}

    decadal_list = [{'palace': p['name'], 'branch': p['earthly_branch'],
                     'stem_branch': p.get('decadal_dizhi', ''), 'range': p.get('decadal_range', '')}
                    for p in chart['palaces'] if p.get('decadal_range')]

    probe = chart_obj.horoscope(f'{today.year}-{today.month}-{today.day}')
    h_year = chart_obj.horoscope(f'{target_year}-6-15')

    block = {
        'method': 'iztro-py native horoscope',
        'generated_at': today.isoformat(),
        'note': 'roles 表示该运限下十二宫的角色重排（例: 本命夫妻宫在当前大限兼任大限命宫）',
        'decadal_list': decadal_list,
        'current_decadal': _layer_info(probe.decadal, '当前大限', chart['palaces'], cn_by_index, '大限'),
        'small_limit': _layer_info(probe.age, '小限（当年）', chart['palaces'], cn_by_index, '小限'),
        'current_yearly': _layer_info(h_year.yearly, f'{target_year} 流年', chart['palaces'], cn_by_index, '流年'),
        'current_monthly': _layer_info(probe.monthly, '流月（当月）', chart['palaces'], cn_by_index, '流月'),
    }

    birth_year = chart.get('birth_year')
    if birth_year:
        vage = target_year - birth_year + 1
        block['virtual_age'] = vage
        for p in chart['palaces']:
            rng = p.get('decadal_range', '')
            if '-' in rng:
                a, b = rng.split('-')[:2]
                if a.isdigit() and int(a) <= vage <= int(b):
                    block['current_decadal_range'] = rng
                    block['current_decadal_palace'] = p['name']
                    break
    return block


def build_star_index(palaces):
    idx = {}
    for p in palaces:
        for d in p.get('major_stars_detail', []) + p.get('minor_stars_detail', []):
            idx[d['star']] = {
                'palace': p['name'], 'branch': p['earthly_branch'],
                'brightness': d.get('brightness', ''),
                'birth_mutagen': d.get('birth_mutagen', ''),
            }
    return idx


def build_summary(chart, patterns, tri, metrics, horoscope_block):
    """面向 LLM 的盘面速览（纯文本，放进 gezhi_analysis.summary）"""
    palaces = chart['palaces']
    ming = next((p for p in palaces if '命宫' in p.get('tags', [])), palaces[0])
    body = next((p for p in palaces if '身宫' in p.get('tags', [])), None)
    stars = '/'.join(f"{d['star']}({d.get('brightness', '?')})" for d in ming['major_stars_detail']) or '空宫借星'
    qm = metrics['quant_metrics']
    lines = [
        f"命宫在{ming['earthly_branch']}（{ming['dizhi']}）主星: {stars}; "
        f"三方四正{tri['triangle_branches']}会 {', '.join(tri['triangle_majors']) or '无主星'}; "
        f"煞星 {tri['triangle_sha_count']} 颗",
    ]
    if body:
        lines.append(f"身宫落{body['name']}({body['earthly_branch']})")
    if patterns:
        p0 = patterns[0]
        lines.append(f"主格局: {p0['name']}（纯度 {p0['purity']}，{'严格成格' if p0['strict'] else '疑似/宽松'}）"
                     + (f"; 其余: {', '.join(p['name'] for p in patterns[1:])}" if len(patterns) > 1 else ''))
    ym = chart.get('year_mutagens', [])
    if ym:
        lines.append("生年四化: " + '; '.join(f"{m['star']}{m['mutagen']}入{m['palace']}({m['branch']})" for m in ym))
    fly_ji = [f for f in ming.get('fly_mutagens', []) if f['mutagen'] == '化忌']
    if fly_ji:
        lines.append("命宫宫干飞忌: " + '; '.join(f"{f['star']}化忌入{f['to_palace']}({f['to_branch']})" for f in fly_ji))
    if horoscope_block:
        cd = horoscope_block.get('current_decadal')
        cy = horoscope_block.get('current_yearly')
        if cd:
            lines.append(f"当前大限: {cd.get('palace')}({cd.get('stem_branch')})")
        if cy:
            lines.append(f"{horoscope_block.get('virtual_age', '?')}虚岁行 {cy.get('stem_branch')} 流年，流年命宫在{cy.get('palace')}")
    lines.append(f"量化: 胆识{qm['decision_aggressiveness']}/抗压{qm['fluctuation_resilience']}/风险{qm['risk_tolerance']}（依据见 metric_basis）")
    return '\n'.join(lines)


# 各格局的对外别名与描述（兼容旧 tech_alias/description 消费方：前端格局卡 + HTML 报告）
PATTERN_META = {
    'SHA_PO_LANG': {
        'alias': 'The Breakthrough Operator (脉冲式破局先锋)',
        'desc': '人生范式为脉冲式跃迁：冷启动破局能力强，适合动态博弈、开创性任务与高压竞争环境，忌长期静态重复的岗位',
    },
    'ZIFU_WUXIANG': {
        'alias': 'The Sovereign Platform (平台与资源整合型架构)',
        'desc': '核心策略是稳健经营与资源整合：适合管理、平台型业务与长期资产构建，优势在守成中扩张而非白手豪赌',
    },
    'JI_YUE_TONG_LIANG': {
        'alias': 'The System Operator (高精算力系统与战略方案执行者)',
        'desc': '核心策略是专业深度与流程掌控：适合公教、研究、企划、幕僚与技术专家路线，以规则的深度迭代而非秩序的彻底摧毁取胜',
    },
    'YANG_LIANG_CHANG_LU': {
        'alias': 'The Certified Scholar (考试与专业权威路线)',
        'desc': '学术与证照加持的路线：竞争性考试、专业认证、医法教研领域尤佳',
    },
    'JU_RI_TONG_GONG': {
        'alias': 'The Stage Speaker (表达型竞争者)',
        'desc': '口才与舞台是核心资产：适合媒体、教学、销售、法务与一切靠表达取胜的赛道',
    },
    'FUXIANG_ZHAOYUAN': {
        'alias': 'The Steward (衣禄丰足的辅弼管家)',
        'desc': '衣食无缺的辅弼格局：适合管理协同、后勤保障与稳健平台内的大管家角色',
    },
    'KUI_YUE': {
        'alias': 'The Protected Talent (贵人提携型)',
        'desc': '一生贵人缘厚：多长辈与体制提携，宜顺势借力、少单打独斗',
    },
}


def build_description(primary, ming_palace, tri):
    """动态描述: 格局基调 + 本盘命宫实况（亮度/煞星/纯度），前端格局卡与 AI 共用"""
    meta = PATTERN_META.get(primary['key'])
    if not meta:
        return ''
    parts = [meta['desc']]
    detail = ming_palace.get('major_stars_detail', [])
    if detail:
        bright = '/'.join(f"{d['star']}({d.get('brightness', '?')})" for d in detail)
        parts.append(f"本盘命宫{ming_palace['dizhi']}坐{bright}")
        weak = [d['star'] for d in detail if d.get('brightness') == '陷']
        if weak:
            parts.append(f"{'、'.join(weak)}落陷，特质易内耗或晚发，需环境激发")
    sha = tri['triangle_sha_count']
    parts.append(f"三方四正煞星 {sha} 颗" + ("，波动与磨砺明显" if sha >= 3 else "，盘面相对干净"))
    if not primary['strict']:
        parts.append("格局纯度中等（判据宽松/含借星），以上描述作参考基调而非定论")
    return '；'.join(p.rstrip('。') for p in parts) + '。'


def enrich_v2(chart, chart_obj, target_year):
    """主入口: 在 enrich_chart（v2.1）之后调用，全部为增量字段，不改动旧字段语义"""
    palaces = chart.get('palaces', [])
    by_branch = {p['earthly_branch']: p for p in palaces}
    if not palaces:
        return chart

    # ---- 亮度映射（chart_obj → {地支: {星名: 亮度}}）----
    brightness = {}
    for p in chart_obj.palaces:
        br = EN_BRANCH.get(p.earthly_branch, p.earthly_branch)
        m = {}
        for s in list(p.major_stars) + list(p.minor_stars):
            try:
                m[s.translate_name()] = getattr(s, 'brightness', None)
            except Exception:
                pass
        brightness[br] = m

    # ---- 宫级增强 ----
    for p in palaces:
        br_brightness = brightness.get(p['earthly_branch'], {})
        birth_mu = {m['star']: m['mutagen'] for m in p.get('mutagens', [])}

        p['major_stars_detail'] = [build_star_detail(n, br_brightness.get(n), birth_mu.get(n), True)
                                   for n in p['major_stars']]
        p['minor_stars_detail'] = [build_star_detail(n, br_brightness.get(n), birth_mu.get(n), False)
                                   for n in p['minor_stars']]

        p['sanfang_branches'] = sanfang_branches(p['earthly_branch'])
        fly, self_m = palace_fly_mutagens(p['heavenly_stem'], p['earthly_branch'], by_branch)
        p['fly_mutagens'] = fly
        p['self_mutagens'] = self_m
        p['deemed_mutagens'] = deemed_mutagens(p, by_branch)
        _, _, sha = triangle_stats(by_branch, p['sanfang_branches'])
        p['sha_count'] = sha

    # ---- 杂曜完整列表（palace['adjective_stars'] 保持原截断以兼容前端/HTML）----
    for p in palaces:
        src = next((cp for cp in chart_obj.palaces
                    if EN_BRANCH.get(cp.earthly_branch, cp.earthly_branch) == p['earthly_branch']), None)
        if src is not None and hasattr(src, 'adjective_stars'):
            full = []
            for s in (src.adjective_stars or []):
                try:
                    full.append(s.translate_name())
                except Exception:
                    pass
            p['adjective_stars_full'] = full

    # ---- 命宫三方四正聚合摘要 ----
    ming_palace = next((p for p in palaces if '命宫' in p.get('tags', [])), palaces[0])
    sb = ming_palace['sanfang_branches']
    majors, mutagens, sha = triangle_stats(by_branch, sb)
    ming_palace['sanfang_summary'] = {
        'branches': sb, 'main_stars': majors, 'mutagens': mutagens, 'sha_count': sha,
    }

    # ---- 格局 v2 + 动态量化 ----
    patterns, tri = evaluate_patterns_v2(by_branch, ming_palace)
    metrics = dynamic_metrics(patterns, tri, ming_palace)

    ga = chart.get('gezhi_analysis') or {}
    if patterns:
        primary = patterns[0]
        ga['gezhi_name'] = primary['name']  # 兼容旧消费方: 取纯度最高者
        meta = PATTERN_META.get(primary['key'])
        if meta:
            ga['tech_alias'] = meta['alias'] + ('·疑似' if not primary['strict'] else '')
            ga['description'] = build_description(primary, ming_palace, tri)
    ga['patterns'] = patterns
    ga['quant_metrics'] = metrics['quant_metrics']
    ga['metric_basis'] = metrics['metric_basis']
    ga['triangle'] = {'branches': tri['triangle_branches'], 'majors': tri['triangle_majors'],
                      'mutagens': tri['triangle_mutagens'], 'sha_count': tri['triangle_sha_count']}
    ga['method'] = 'v3-multi-pattern'

    # ---- 星曜索引 + 运限块 ----
    horoscope_block = build_horoscope_block(chart_obj, chart, target_year)
    ga['star_index'] = build_star_index(palaces)
    ga['summary'] = build_summary(chart, patterns, tri, metrics, horoscope_block)

    tta = chart.get('time_travel_analysis') or {}
    tta['horoscope'] = horoscope_block

    chart['gezhi_analysis'] = ga
    chart['time_travel_analysis'] = tta
    return chart
