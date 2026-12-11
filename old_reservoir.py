#!/usr/bin/env python3
"""old-reservoir-triage：老旧水库改造提升 风险隐患台账批量初判（一库一策初判卡）。

依据（都是公开免费文件）：
- 水利部办公厅《老旧水库改造提升技术指南》（办运管〔2026〕157号）
  二(一)1 失事后果、2 防洪能力、5 风险评估六项重大风险条件；二(二) 分类处置；三 复核分工
- 水利部办公厅 国家发展改革委办公厅《老旧水库改造提升项目建设管理办法》（办运管〔2026〕162号，2026-10-15）
  第七、八、九、十、十四、十七条
- SL 252-2017《水利水电工程等级划分及洪水标准》表 3.0.1、4.2.1、4.2.2、5.2.1、5.2.2，第 5.2.3、5.2.4、5.2.5 条
- 《水库降等与报废管理办法》（水利部令第 58 号，2025-12-01 施行）第五、六、八、十条
- 《水库大坝安全鉴定办法》：竣工验收后 5 年内首次鉴定，以后每隔 6～10 年一次

本工具只做“初判”和“查漏”，帮评估单位/县水利局把台账里的水库先排个队、把该复核的项列出来；
风险等级和处置方式最终以有资质单位的评估报告和复核意见为准。只用 Python 标准库。
"""
import argparse
import csv
import io
import json
import os
import sys

__version__ = '0.1.0'

INF = float('inf')

# ---------------------------------------------------------------- SL 252-2017 表
# 表 3.0.1 水库总库容（万 m³）下限 → 等别、规模
GRADES = [(100000, 1, 'Ⅰ', '大(1)型'), (10000, 2, 'Ⅱ', '大(2)型'), (1000, 3, 'Ⅲ', '中型'),
          (100, 4, 'Ⅳ', '小(1)型'), (10, 5, 'Ⅴ', '小(2)型')]
# 表 4.2.2 水库大坝提级指标（坝高，m）：2、3 级大坝超过时级别可提高一级，但洪水标准可不提高
HEIGHT_UP = {2: {'土石坝': 90, '混凝土坝': 130}, 3: {'土石坝': 70, '混凝土坝': 100}}
# 表 5.2.1 山区、丘陵区：(下限, 上限) 重现期（年）
MT_DESIGN = {1: (500, 1000), 2: (100, 500), 3: (50, 100), 4: (30, 50), 5: (20, 30)}
MT_CHECK = {
    '土石坝': {1: (5000, 10000), 2: (2000, 5000), 3: (1000, 2000), 4: (300, 1000), 5: (200, 300)},
    '混凝土坝': {1: (2000, 5000), 2: (1000, 2000), 3: (500, 1000), 4: (200, 500), 5: (100, 200)},
}
# 表 5.2.2 平原、滨海区（不分坝型）
PL_DESIGN = {1: (100, 300), 2: (50, 100), 3: (20, 50), 4: (10, 20), 5: (10, 10)}
PL_CHECK = {1: (1000, 2000), 2: (300, 1000), 3: (100, 300), 4: (50, 100), 5: (20, 50)}

# 指南二(一)1：失事后果判别距离（km）
JUDGE_KM = {'大型': 50, '中型': 30, '小型': 20}
# 管理办法第十四条：中央预算内投资支持比例
CENTRAL_SHARE = {'东部': 0.6, '中部': 0.7, '西部': 0.8, '东北': 0.8}

DEADLINES = [
    ('2026-12-31', '力争全面完成排查评估（水利部专项行动推进会议，新华社 2026-10-13）'),
    ('2027-03-31', '力争完成评估成果复核（同上）'),
]

COLUMNS = [
    ('名称', '水库名称'),
    ('地区', '东部/中部/西部/东北，用于算中央投资比例'),
    ('管理层级', '部直管/流域直管/省管/市管/县管'),
    ('建成年份', '如 1972'),
    ('总库容万m3', '水库最高水位以下静库容，万 m³'),
    ('坝型', '土石坝/混凝土坝/浆砌石坝/混合（混合按土石坝）'),
    ('最大坝高m', ''),
    ('地形', '山区丘陵/平原滨海'),
    ('现状设计洪水重现期', '年，如 50'),
    ('现状校核洪水重现期', '年，如 1000；可能最大洪水填 PMF'),
    ('原设计洪峰m3s', '原设计（或上次除险加固采用）设计洪峰'),
    ('复核设计洪峰m3s', '本次复核设计洪峰'),
    ('原设计洪量万m3', '可空'),
    ('复核设计洪量万m3', '可空'),
    ('下游特别重要对象', '判别距离内有县城及以上城市/Ⅱ级及以上重要基础设施/大型危化企业：是/否'),
    ('下游重要对象', '判别距离内有集镇/Ⅲ级重要基础设施/中型危化企业：是/否'),
    ('下游对象说明', '如 “下游 12km 某县城，常住 8 万人”'),
    ('暴雨集中来源区', '控制流域内有暴雨洪水集中来源区：是/否'),
    ('有泄洪设施', '是/否'),
    ('泄流能力满足', '按复核洪水和标准：是/否/未复核'),
    ('坝顶高程满足', '坝顶/防浪墙顶/防渗体顶高程：是/否/未复核'),
    ('非常溢洪道能自溃', '有自溃式非常溢洪道时填：是/否；没有就空'),
    ('连溃风险', '梯级洪水标准不协调、存在连溃风险：是/否'),
    ('安全鉴定类别', '一类/二类/三类/未鉴定'),
    ('安全鉴定年份', '如 2019'),
    ('严重安全隐患', '有就写明（渗漏、涵管、滑坡、闸门启闭失效、液化等），没有就空'),
    ('功能萎缩或被替代', '原设计功能萎缩丧失或已被其他工程替代：是/否'),
    ('库容基本淤满', '是/否'),
    ('设计规模需重大变化', '按新洪水/标准，死水位/正常蓄水位/汛限水位等要大改：是/否/未知'),
    ('局部改造不可行', '局部改造无法满足防洪要求或技术不可行：是/否/未知'),
    ('功能重要不可替代', '是/否（拆除重建的前提）'),
    ('雨水情测报满足', '是/否'),
    ('大坝安全监测满足', '是/否'),
]


# ---------------------------------------------------------------- 小工具
def yes(v):
    return str(v or '').strip() in ('是', 'Y', 'y', 'yes', 'Yes', 'TRUE', 'true', '1', '有', '√')


def no(v):
    return str(v or '').strip() in ('否', 'N', 'n', 'no', 'No', 'FALSE', 'false', '0', '无', '×')


def num(v):
    s = str(v or '').strip().replace(',', '').replace('，', '')
    if not s:
        return None
    if s.upper() in ('PMF', '可能最大洪水'):
        return INF
    try:
        return float(s)
    except ValueError:
        return None


def rp_txt(x):
    if x is None:
        return '未填'
    if x == INF:
        return 'PMF'
    return f'{x:g} 年一遇'


def rng_txt(r, pmf=False):
    lo, hi = r
    top = 'PMF 或 10000' if pmf else f'{hi:g}'
    return f'{top}～{lo:g}' if lo != hi else f'{lo:g}'


def dam_family(t):
    t = str(t or '').strip()
    if '混合' in t:
        return '土石坝', '混合坝型按土石坝洪水标准（SL 252 第 5.2.3 条）'
    if '混凝土' in t or '浆砌' in t or '砌石' in t:
        return '混凝土坝', ''
    return '土石坝', ''


def grade_of(storage_wan):
    """SL 252 表 3.0.1 按总库容（万 m³）定等别；返回 (等别数字, 罗马, 规模) 或 None。"""
    if storage_wan is None:
        return None
    for lo, n, roman, scale in GRADES:
        if storage_wan >= lo:
            return n, roman, scale
    return None


def scale_class(n):
    return '大型' if n <= 2 else ('中型' if n == 3 else '小型')


def flood_standard(level, family, terrain):
    """返回 (设计范围, 校核范围, 校核上限是否写 PMF)。"""
    if terrain == '平原滨海':
        return PL_DESIGN[level], PL_CHECK[level], False
    return MT_DESIGN[level], MT_CHECK[family][level], (family == '土石坝' and level == 1)


# ---------------------------------------------------------------- 单库初判
def assess(row, year=2026):
    r = {k: str(row.get(k, '') or '').strip() for k, _ in COLUMNS}
    out = {'名称': r['名称'] or '（未命名）', 'notes': [], 'missing': [], 'triggers': [], 'checks': []}
    storage = num(r['总库容万m3'])
    g = grade_of(storage)
    if g is None:
        out['error'] = ('总库容没填或不是数字' if storage is None
                        else f'总库容 {storage:g} 万 m³ 不足 10 万 m³，不在 SL 252 表 3.0.1 水库分等范围：实际库容已萎缩到这个量级的，可按《水库降等与报废管理办法》第五条论证降为塘坝，并明确管理责任主体（第七条）')
        return out
    level, roman, scale = g
    sc = scale_class(level)
    family, fam_note = dam_family(r['坝型'])
    terrain = '平原滨海' if ('平原' in r['地形'] or '滨海' in r['地形']) else '山区丘陵'
    if not r['地形']:
        out['missing'].append('地形（默认按山区丘陵）')
    if fam_note:
        out['notes'].append(fam_note)
    out.update({'等别': roman, '规模': scale, '规模类': sc, '大坝级别': level, '坝型按': family, '地形按': terrain})

    # 4.2.2 坝高提级（洪水标准可不提高）
    h = num(r['最大坝高m'])
    if level in HEIGHT_UP and h is not None and h > HEIGHT_UP[level][family]:
        out['notes'].append(f'坝高 {h:g} m 超过 SL 252 表 4.2.2 的 {HEIGHT_UP[level][family]} m，大坝级别可提为 {level-1} 级，'
                            '但洪水标准可不提高（本工具按原级别查洪水标准）')

    # ---------- 1 失事后果
    km = JUDGE_KM[sc]
    if yes(r['下游特别重要对象']):
        conseq = '特别重大灾害'
    elif yes(r['下游重要对象']):
        conseq = '重大灾害'
    elif no(r['下游特别重要对象']) and no(r['下游重要对象']):
        conseq = '未达重大'
    else:
        conseq = '未判别'
        out['missing'].append(f'下游 {km} km 左右范围内的保护对象（特别重要/重要）')
    out['失事后果'] = conseq
    out['判别距离km'] = km
    if level == 5:
        out['notes'].append('小(2)型水库可简化失事后果分析内容（指南二(一)1）')

    # ---------- 2 防洪能力：洪水标准
    d_rng, c_rng, c_pmf = flood_standard(level, family, terrain)
    out['规范设计标准'] = rng_txt(d_rng)
    out['规范校核标准'] = rng_txt(c_rng, c_pmf)
    important = conseq in ('特别重大灾害', '重大灾害')
    rain = yes(r['暴雨集中来源区'])
    need_d, need_c = d_rng[0], c_rng[0]
    basis = []
    if important or rain:
        need_d, need_c = d_rng[1], c_rng[1]
        basis.append('下游保护对象重要或有暴雨洪水集中来源区，可取同级标准范围上限（指南二(一)2(2)3)）')
    if conseq == '特别重大灾害' and terrain == '山区丘陵':
        if family == '土石坝' and level == 1:
            need_c = 10000
            basis.append('下游特别重要的 1 级土石坝，校核洪水应取 10000 年一遇或 PMF（指南 1)、SL 252 第 5.2.4 条）')
        elif family == '土石坝':
            up = MT_CHECK['土石坝'][level - 1]
            need_c = max(need_c, up[0])
            basis.append(f'下游特别重要的 {level} 级土石坝，经论证校核标准可提高一级，即按 {level-1} 级 '
                         f'{rng_txt(up, level - 1 == 1)}（指南 2)）')
            if level == 5:
                basis.append('注意：SL 252 第 5.2.4 条写的是“2～4 级可提高一级”，指南 2) 写“2～5 级”，5 级坝提级以指南为依据')
        elif level == 1:
            basis.append('洪水漫顶将造成特别重大灾害的 1 级混凝土坝/浆砌石坝，经研究论证可取 10000 年一遇或 PMF（指南 1)、SL 252 第 5.2.5 条）')
    if conseq == '特别重大灾害' and terrain == '平原滨海':
        basis.append('平原滨海区水库：指南的提级原则需专门论证，本工具只按上限比较')
    if yes(r['连溃风险']):
        basis.append('梯级洪水标准不协调、存在连溃风险，经论证洪水标准可适当提高（指南 4)）')
    out['建议复核标准'] = f'设计≥{need_d:g} 年一遇，校核≥{"10000 年一遇或 PMF" if need_c >= 10000 else f"{need_c:g} 年一遇"}'
    out['标准依据'] = basis

    cur_d, cur_c = num(r['现状设计洪水重现期']), num(r['现状校核洪水重现期'])
    low_flags = []
    if cur_d is None or cur_c is None:
        out['missing'].append('现状设计/校核洪水重现期')
    else:
        if cur_d < d_rng[0]:
            low_flags.append(f'现状设计 {rp_txt(cur_d)} 低于 SL 252 下限 {d_rng[0]:g} 年')
        elif cur_d < need_d:
            low_flags.append(f'现状设计 {rp_txt(cur_d)} 低于建议取值 {need_d:g} 年（上限）')
        if cur_c < c_rng[0]:
            low_flags.append(f'现状校核 {rp_txt(cur_c)} 低于 SL 252 下限 {c_rng[0]:g} 年')
        elif cur_c < need_c:
            low_flags.append(f'现状校核 {rp_txt(cur_c)} 低于建议取值 {"10000 年/PMF" if need_c >= 10000 else f"{need_c:g} 年"}')
    out['现状标准'] = f'设计 {rp_txt(cur_d)}，校核 {rp_txt(cur_c)}'

    # 设计洪水变化
    inc = []
    for a, b, lab in (('原设计洪峰m3s', '复核设计洪峰m3s', '洪峰'), ('原设计洪量万m3', '复核设计洪量万m3', '洪量')):
        x, y = num(r[a]), num(r[b])
        if x and y is not None and x > 0:
            inc.append((lab, (y - x) / x))
    if not inc:
        out['missing'].append('原设计/复核设计洪峰（算设计洪水变化幅度）')
    out['设计洪水变化'] = '，'.join(f'{lab}{p:+.1%}' for lab, p in inc) or '未填'

    # ---------- 3 风险评估：六项（指南二(一)5）
    T = out['triggers']
    if important:
        T.append(f'(1) 下游有{"特别重要" if conseq == "特别重大灾害" else "重要"}保护对象，失事将造成{conseq}')
    big = [f'{lab}{p:+.1%}' for lab, p in inc if p >= 0.10 - 1e-9]
    if big:
        T.append(f'(2) 设计洪水较原成果增大 10% 以上（{"，".join(big)}）')
    if low_flags:
        T.append('(3) 设计/校核洪水标准偏低：' + '；'.join(low_flags))
    flood_pass = []
    if no(r['有泄洪设施']):
        flood_pass.append('无泄洪设施')
    if no(r['泄流能力满足']):
        flood_pass.append('泄流能力不足')
    if no(r['坝顶高程满足']):
        flood_pass.append('坝顶/防浪墙顶/防渗体顶高程不足')
    if no(r['非常溢洪道能自溃']):
        flood_pass.append('非常溢洪道设计条件下不能自溃')
    if flood_pass:
        T.append('(4) 洪水不能安全下泄：' + '、'.join(flood_pass))
    for k in ('泄流能力满足', '坝顶高程满足'):
        if not r[k] or '未' in r[k]:
            out['missing'].append(k.replace('满足', '') + '复核（指南二(一)2(3)）')
    if yes(r['连溃风险']):
        T.append('(5) 存在连溃风险')
    hazard = '' if no(r['严重安全隐患']) else r['严重安全隐患']
    cls3 = '三' in r['安全鉴定类别']
    if hazard:
        T.append(f'(6) 大坝自身存在严重安全隐患：{hazard}')
    elif cls3:
        T.append('(6) 安全鉴定为三类坝（按严重安全隐患计入，请核对鉴定报告的主要问题）')

    risk = '重大风险' if T else '一般风险'
    if not T and (out['missing'] or conseq == '未判别'):
        risk = '一般风险（资料不全，待补）'
    out['风险等级'] = risk

    # 安全鉴定周期
    y_build, y_cert = num(r['建成年份']), num(r['安全鉴定年份'])
    if y_build:
        out['坝龄'] = int(year - y_build)
    if '未' in r['安全鉴定类别'] or (not r['安全鉴定类别'] and not y_cert):
        out['notes'].append('没有安全鉴定结论：按《水库大坝安全鉴定办法》应尽快鉴定（竣工验收后 5 年内首次，以后每 6～10 年一次）')
    elif y_cert and year - y_cert > 10:
        out['notes'].append(f'上次安全鉴定 {int(y_cert)} 年，已超过 10 年，应安排新一轮鉴定')

    # ---------- 4 分类处置（指南二(二)）
    flood_bad = bool(big or low_flags or flood_pass)
    func_gone = yes(r['功能萎缩或被替代'])
    silted = yes(r['库容基本淤满'])
    actions = []
    if risk.startswith('一般'):
        disp = '加强运行管护'
        actions.append('加强监测管理设施建设和维修养护，强化雨水情监测预报预警，科学调度，落实安全管理和应急处置（指南二(一)5）')
    elif func_gone or silted:
        disp = '降等或报废（候选）'
        why = []
        if func_gone:
            why.append('原设计功能萎缩丧失或已被替代')
        if silted:
            why.append('库容基本淤满')
        actions.append('；'.join(why) + '。对照《水库降等与报废管理办法》第五条（降等）、第六条（报废）论证；'
                       '报废原则上拆除大坝，不全拆的要满足安全行洪（第七条）')
        if flood_bad or T:
            actions.append('论证期间仍按重大风险水库落实度汛措施')
    elif (level == 1 and family == '土石坝' and cur_c is not None and cur_c >= 10000 and not (big or low_flags or flood_pass or hazard or cls3)
          and not yes(r['连溃风险'])):
        disp = '加强运行管护'
        actions.append('1 级大坝校核标准已达规范上限且运行基本正常，加强运行管护（指南二(二)）')
    elif flood_bad:
        if yes(r['局部改造不可行']) and yes(r['设计规模需重大变化']):
            if yes(r['功能重要不可替代']):
                disp = '改造提升-加高扩容或拆除重建（需比选）'
            else:
                disp = '改造提升-加高扩容'
        elif yes(r['局部改造不可行']):
            disp = '改造提升-拆除重建（候选）' if yes(r['功能重要不可替代']) else '改造提升-加高扩容（候选）'
        elif yes(r['设计规模需重大变化']):
            disp = '改造提升-加高扩容'
        else:
            disp = '改造提升-局部改造'
        if disp.endswith('局部改造'):
            m = []
            if '无泄洪设施' in flood_pass:
                m.append('增建泄洪设施')
            elif '泄流能力不足' in flood_pass or big or low_flags:
                m.append('优先新增或改扩建泄洪设施（统筹下游河道承泄能力）')
            if '非常溢洪道设计条件下不能自溃' in flood_pass:
                m.append('改建不能自溃的非常溢洪道')
            if '坝顶/防浪墙顶/防渗体顶高程不足' in flood_pass:
                m.append('坝体加固培厚或加高/增设防浪墙（复核稳定和防渗衔接）')
            if hazard or cls3:
                m.append('大坝安全隐患处理（渗流/结构/抗震/金属结构）')
            if conseq == '特别重大灾害':
                m.append('城市上游“头顶库”可做坝顶硬化、坝坡长期防护')
            actions.append('局部改造措施：' + '；'.join(m or ['按复核结果定']))
        if cls3:
            actions.append('安全鉴定为三类坝但洪水标准不满足，归入改造提升而不是常规除险加固（指南二(二)1）')
    elif cls3:
        disp = '除险加固'
        actions.append('三类坝、洪水标准满足要求，按病险水库除险加固政策“随病随治”（指南二(二)2）')
    elif hazard:
        disp = '改造提升-局部改造'
        actions.append('局部改造措施：大坝安全隐患处理（渗流/结构/抗震/金属结构）')
    else:
        disp = '加强运行管护（按提级后标准复核通过时）'
        actions.append('仅因下游保护对象重要或连溃风险评为重大风险：按建议标准完成防洪能力复核；'
                       '满足的加强运行管护，校核标准未提级或未取上限的大中型水库，可提出遭遇比校核标准高一级洪水时的防护措施（指南二(三)6）')
    if no(r['雨水情测报满足']):
        actions.append('补雨量站、出入库流量测报设施（指南二(三)5）')
    if no(r['大坝安全监测满足']):
        if sc in ('大型', '中型') and disp.startswith('加强') :
            actions.append('大中型水库缺大坝安全监测：可单独走“大中型水库大坝安全监测设施建设项目”（管理办法第二条）')
        else:
            actions.append('同步完善大坝安全监测设施（管理办法第二条）')
    out['处置建议'] = disp
    out['措施'] = actions

    # ---------- 5 程序：复核、审查、法人、资金
    mgmt = r['管理层级']
    if '部' in mgmt or '流域' in mgmt:
        review = '流域管理机构（直管水库）组织评估，按规模由水利部/流域机构复核'
    else:
        review = {'大型': '水利部组织水利水电规划设计总院复核（经流域机构初步复核）',
                  '中型': '流域管理机构组织复核', '小型': '省级水行政主管部门组织复核'}[sc]
    out['评估复核'] = review
    proc = []
    if disp.startswith('改造提升-局部'):
        proc.append('项目建议书和可研可合并编报，严格履行初设；可研省级发改审批，初设省级水利或发改审批（管理办法第九、十条）')
        proc.append({'大型': '技术审查：水利部', '中型': '技术审查：流域管理机构', '小型': '技术审查：省级水行政主管部门'}[sc] + '（提级管理）')
    elif disp.startswith('改造提升'):
        proc.append('加高扩容、拆除重建按新建水库程序和政策开展前期工作（管理办法第九条）')
    elif disp.startswith('除险加固'):
        proc.append('按病险水库除险加固有关程序和政策执行（管理办法第九条）')
    elif disp.startswith('降等'):
        if '部' in mgmt or '流域' in mgmt:
            who = '水利部'
        elif '省' in mgmt:
            who = '流域管理机构'
        elif sc == '大型' or '市' in mgmt:
            who = '省级水行政主管部门'
        else:
            who = '市级水行政主管部门'
        proc.append(f'降等/报废审批机关：{who}，收到申请 3 个月内批复（58 号令第八、十条）；'
                    '降等后要修订调度规程和应急预案、重划管理与保护范围、重定生态流量目标')
    if disp.startswith('改造提升') or disp.startswith('除险'):
        if '部' in mgmt or '流域' in mgmt:
            lp = '水利部或流域管理机构组建'
        elif sc == '大型' or '省' in mgmt or (h is not None and h > 70):
            lp = '省级人民政府或其授权部门（或授权市级）组建'
        elif sc == '中型' or '市' in mgmt:
            lp = '市级人民政府或其授权部门组建'
        else:
            lp = '县级人民政府或其授权部门组建，小型水库可集中建设管理'
        proc.append('项目法人：' + lp + '（管理办法第十七条）')
        reg = r['地区']
        if reg in CENTRAL_SHARE and not ('部' in mgmt or '流域' in mgmt):
            proc.append(f'中央预算内投资支持比例：{reg} {CENTRAL_SHARE[reg]:.0%}，其余地方配套（管理办法第十四条）')
        elif '部' in mgmt or '流域' in mgmt:
            proc.append('中央直管水库：中央预算内投资全额安排（管理办法第十四条）')
    out['程序'] = proc
    return out


# ---------------------------------------------------------------- 读写
def read_rows(path):
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return list(csv.DictReader(io.StringIO(text)))


ORDER = {'重大风险': 0, '一般风险（资料不全，待补）': 1, '一般风险': 2}


def card(o):
    L = [f'## {o["名称"]}', '']
    if o.get('error'):
        return '\n'.join(L + [f'- 无法判断：{o["error"]}', ''])
    L.append(f'- 规模：{o["规模"]}（{o["等别"]} 等，大坝 {o["大坝级别"]} 级，{o["坝型按"]}，{o["地形按"]}）' + (f'，坝龄 {o["坝龄"]} 年' if o.get('坝龄') else ''))
    L.append(f'- **风险等级：{o["风险等级"]}**；**处置建议：{o["处置建议"]}**')
    L.append(f'- 失事后果：{o["失事后果"]}（判别范围：下游约 {o["判别距离km"]} km）')
    L.append(f'- 洪水标准：现状 {o["现状标准"]}；SL 252 本级 设计 {o["规范设计标准"]}、校核 {o["规范校核标准"]}；建议复核 {o["建议复核标准"]}')
    for b in o['标准依据']:
        L.append(f'  - {b}')
    L.append(f'- 设计洪水变化：{o["设计洪水变化"]}')
    if o['triggers']:
        L.append('- 命中重大风险条件（指南二(一)5，满足一项即为重大风险）：')
        L += [f'  - {t}' for t in o['triggers']]
    if o['措施']:
        L.append('- 措施：')
        L += [f'  - {a}' for a in o['措施']]
    L.append(f'- 评估复核：{o["评估复核"]}')
    for p in o['程序']:
        L.append(f'- {p}')
    if o['missing']:
        L.append('- **待补资料**：' + '；'.join(dict.fromkeys(o['missing'])))
    for n in o['notes']:
        L.append(f'- 提示：{n}')
    L.append('')
    return '\n'.join(L)


def cmd_triage(a):
    rows = read_rows(a.csv)
    res = [assess(r, a.year) for r in rows]
    os.makedirs(a.out, exist_ok=True)
    res_sorted = sorted(res, key=lambda o: (1 if o.get('error') else 0, ORDER.get(o.get('风险等级'), 3), -len(o.get('triggers', []))))
    fields = ['名称', '规模', '大坝级别', '失事后果', '风险等级', '命中条件', '处置建议', '现状标准', '建议复核标准', '设计洪水变化', '评估复核', '待补资料']
    with open(os.path.join(a.out, 'summary.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(fields)
        for o in res_sorted:
            if o.get('error'):
                w.writerow([o['名称'], '', '', '', '无法判断', '', o['error']] + [''] * 5)
                continue
            w.writerow([o['名称'], o['规模'], o['大坝级别'], o['失事后果'], o['风险等级'],
                        ' '.join(t[:3] for t in o['triggers']), o['处置建议'], o['现状标准'], o['建议复核标准'],
                        o['设计洪水变化'], o['评估复核'], '；'.join(dict.fromkeys(o['missing']))])
    n_big = sum(1 for o in res if o.get('风险等级') == '重大风险')
    head = ['# 老旧水库风险隐患初判（一库一策初判卡）', '',
            f'共 {len(res)} 座：重大风险 {n_big} 座，其余见下。本表只是初判，最终以有资质单位的评估报告和复核意见为准。', '',
            '时间节点：' + '；'.join(f'{d} {t}' for d, t in DEADLINES), '']
    disp_count = {}
    for o in res:
        disp_count[o.get('处置建议', '无法判断')] = disp_count.get(o.get('处置建议', '无法判断'), 0) + 1
    head.append('处置建议分布：' + '，'.join(f'{k} {v} 座' for k, v in disp_count.items()))
    head.append('')
    with open(os.path.join(a.out, 'report.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(head) + '\n' + '\n'.join(card(o) for o in res_sorted))
    with open(os.path.join(a.out, 'result.json'), 'w', encoding='utf-8') as f:
        json.dump(res_sorted, f, ensure_ascii=False, indent=1, default=lambda x: 'PMF' if x == INF else x)
    for o in res_sorted:
        print(f'{o["名称"]}\t{o.get("规模", "")}\t{o.get("风险等级", "无法判断")}\t{o.get("处置建议", o.get("error", ""))}')
    print(f'\n共 {len(res)} 座，重大风险 {n_big} 座；输出在 {a.out}/（summary.csv、report.md、result.json）')
    if a.strict and any(o.get('missing') or o.get('error') for o in res):
        return 1
    return 0


def cmd_template(a):
    with open(a.path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow([k for k, _ in COLUMNS])
        w.writerow([d for _, d in COLUMNS])
    print(f'已生成 {a.path}（第二行是填写说明，填数据前删掉）')
    return 0


def cmd_std(a):
    g = grade_of(a.storage)
    if g is None:
        print(f'总库容 {a.storage:g} 万 m³ 不足 10 万 m³，不在 SL 252 表 3.0.1 水库分等范围')
        return 1
    level, roman, scale = g
    fam, note = dam_family(a.dam)
    terrain = '平原滨海' if a.plain else '山区丘陵'
    d, c, pmf = flood_standard(level, fam, terrain)
    print(f'总库容 {a.storage:g} 万 m³ → {roman} 等 {scale}，主要建筑物（大坝）{level} 级（SL 252 表 3.0.1、4.2.1）')
    if note:
        print(note)
    if a.height and level in HEIGHT_UP and a.height > HEIGHT_UP[level][fam]:
        print(f'坝高 {a.height:g} m 超过表 4.2.2 的 {HEIGHT_UP[level][fam]} m：级别可提为 {level-1} 级，洪水标准可不提高')
    print(f'{terrain}，{fam}：设计 {rng_txt(d)} 年一遇，校核 {rng_txt(c, pmf)} 年一遇（SL 252 表 {"5.2.2" if a.plain else "5.2.1"}）')
    print(f'失事后果判别范围：下游约 {JUDGE_KM[scale_class(level)]} km（指南二(一)1）')
    if not a.plain and fam == '土石坝':
        if level == 1:
            print('下游特别重要：校核应取 10000 年一遇或 PMF')
        else:
            up = MT_CHECK['土石坝'][level - 1]
            print(f'下游特别重要：经论证校核可提高一级，按 {rng_txt(up, level - 1 == 1)} 年一遇'
                  + ('（SL 252 第 5.2.4 条只写 2～4 级，5 级提级依据是指南）' if level == 5 else ''))
    elif not a.plain and level == 1:
        print('洪水漫顶将造成特别重大灾害：经研究论证，校核可取 10000 年一遇或 PMF（SL 252 第 5.2.5 条）')
    print(f'下游重要或有暴雨集中来源区：可取同级上限，设计 {d[1]:g}、校核 {"PMF 或 10000" if pmf else f"{c[1]:g}"}')
    return 0


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog='old_reservoir', description='老旧水库改造提升 风险隐患台账批量初判（办运管〔2026〕157号指南 + SL 252-2017）')
    ap.add_argument('--version', action='version', version=__version__)
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('template', help='生成空白台账表')
    p.add_argument('path')
    p = sub.add_parser('triage', help='批量初判风险等级和处置方式')
    p.add_argument('csv')
    p.add_argument('--out', default='out')
    p.add_argument('--year', type=int, default=2026, help='算坝龄、鉴定间隔用的当前年份')
    p.add_argument('--strict', action='store_true', help='有待补资料或无法判断的水库时退出码为 1')
    p = sub.add_parser('std', help='按库容查等别、级别和洪水标准')
    p.add_argument('--storage', type=float, required=True, help='总库容，万 m³')
    p.add_argument('--dam', default='土石坝')
    p.add_argument('--height', type=float)
    p.add_argument('--plain', action='store_true', help='平原、滨海区')
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0
    return {'template': cmd_template, 'triage': cmd_triage, 'std': cmd_std}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
