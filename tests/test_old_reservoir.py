import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import old_reservoir as orr  # noqa: E402

BASE = {'名称': 't', '地区': '中部', '管理层级': '县管', '建成年份': '1970', '总库容万m3': '420', '坝型': '土石坝',
        '最大坝高m': '20', '地形': '山区丘陵', '现状设计洪水重现期': '50', '现状校核洪水重现期': '1000',
        '原设计洪峰m3s': '100', '复核设计洪峰m3s': '105', '下游特别重要对象': '否', '下游重要对象': '否',
        '暴雨集中来源区': '否', '有泄洪设施': '是', '泄流能力满足': '是', '坝顶高程满足': '是', '连溃风险': '否',
        '安全鉴定类别': '二类', '安全鉴定年份': '2022', '严重安全隐患': '', '功能萎缩或被替代': '否', '库容基本淤满': '否',
        '雨水情测报满足': '是', '大坝安全监测满足': '是'}


def A(**kw):
    r = dict(BASE)
    r.update(kw)
    return orr.assess(r)


class T(unittest.TestCase):
    def test_grade_bounds(self):
        self.assertEqual(orr.grade_of(10)[2], '小(2)型')
        self.assertEqual(orr.grade_of(99.9)[2], '小(2)型')
        self.assertEqual(orr.grade_of(100)[2], '小(1)型')
        self.assertEqual(orr.grade_of(1000)[2], '中型')
        self.assertEqual(orr.grade_of(10000)[2], '大(2)型')
        self.assertEqual(orr.grade_of(100000)[2], '大(1)型')
        self.assertIsNone(orr.grade_of(9.9))

    def test_tables(self):
        self.assertEqual(orr.flood_standard(1, '土石坝', '山区丘陵'), ((500, 1000), (5000, 10000), True))
        self.assertEqual(orr.flood_standard(4, '混凝土坝', '山区丘陵')[1], (200, 500))
        self.assertEqual(orr.flood_standard(5, '土石坝', '平原滨海'), ((10, 10), (20, 50), False))

    def test_general_risk(self):
        o = A()
        self.assertEqual(o['风险等级'], '一般风险')
        self.assertEqual(o['处置建议'], '加强运行管护')

    def test_flood_increase_10pct_inclusive(self):
        o = A(复核设计洪峰m3s='110')
        self.assertTrue(any(t.startswith('(2)') for t in o['triggers']))
        o = A(复核设计洪峰m3s='109.9')
        self.assertFalse(any(t.startswith('(2)') for t in o['triggers']))

    def test_special_downstream_raises_check(self):
        # 4 级土石坝 下游特别重要：校核按 3 级，最低 1000；现状 500 → 偏低
        o = A(下游特别重要对象='是', 现状校核洪水重现期='500')
        self.assertEqual(o['失事后果'], '特别重大灾害')
        self.assertTrue(any(t.startswith('(3)') for t in o['triggers']))
        self.assertEqual(o['风险等级'], '重大风险')

    def test_level1_earth_needs_10000(self):
        o = A(总库容万m3='150000', 下游特别重要对象='是', 现状设计洪水重现期='1000', 现状校核洪水重现期='5000')
        self.assertTrue(any('10000 年/PMF' in t for t in o['triggers']))
        o = A(总库容万m3='150000', 下游特别重要对象='是', 现状设计洪水重现期='1000', 现状校核洪水重现期='PMF')
        self.assertFalse(any(t.startswith('(3)') for t in o['triggers']))
        self.assertEqual(o['处置建议'], '加强运行管护')

    def test_no_spillway(self):
        o = A(有泄洪设施='否')
        self.assertIn('改造提升-局部改造', o['处置建议'])
        self.assertTrue(any('增建泄洪设施' in a for a in o['措施']))

    def test_class3_flood_ok_is_reinforcement(self):
        o = A(安全鉴定类别='三类')
        self.assertEqual(o['处置建议'], '除险加固')

    def test_class3_flood_bad_is_upgrade(self):
        o = A(安全鉴定类别='三类', 泄流能力满足='否')
        self.assertTrue(o['处置建议'].startswith('改造提升'))

    def test_function_gone(self):
        o = A(安全鉴定类别='三类', 功能萎缩或被替代='是')
        self.assertTrue(o['处置建议'].startswith('降等'))
        self.assertTrue(any('市级水行政主管部门' in p for p in o['程序']))

    def test_raise_scale(self):
        o = A(泄流能力满足='否', 局部改造不可行='是', 设计规模需重大变化='是', 功能重要不可替代='否')
        self.assertEqual(o['处置建议'], '改造提升-加高扩容')
        o = A(泄流能力满足='否', 局部改造不可行='是', 功能重要不可替代='是')
        self.assertEqual(o['处置建议'], '改造提升-拆除重建（候选）')

    def test_mixed_dam_uses_earth(self):
        o = A(坝型='混合')
        self.assertEqual(o['坝型按'], '土石坝')

    def test_height_upgrade_note(self):
        o = A(总库容万m3='5000', 最大坝高m='75')
        self.assertTrue(any('表 4.2.2' in n for n in o['notes']))

    def test_judge_distance(self):
        self.assertEqual(A(总库容万m3='20000')['判别距离km'], 50)
        self.assertEqual(A(总库容万m3='2000')['判别距离km'], 30)
        self.assertEqual(A()['判别距离km'], 20)

    def test_review_and_share(self):
        o = A(有泄洪设施='否', 地区='西部')
        self.assertIn('省级水行政主管部门', o['评估复核'])
        self.assertTrue(any('80%' in p for p in o['程序']))
        o = A(总库容万m3='2000', 有泄洪设施='否', 管理层级='市管', 地区='东部')
        self.assertIn('流域管理机构', o['评估复核'])
        self.assertTrue(any('市级人民政府' in p for p in o['程序']))

    def test_tiny_pond(self):
        o = A(总库容万m3='6')
        self.assertIn('error', o)

    def test_cli_roundtrip(self):
        here = os.path.dirname(os.path.abspath(__file__))
        demo = os.path.join(here, '..', 'examples', 'demo_reservoirs.csv')
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(orr.main(['triage', demo, '--out', d]), 0)
            self.assertTrue(os.path.exists(os.path.join(d, 'report.md')))
            p = os.path.join(d, 'tpl.csv')
            self.assertEqual(orr.main(['template', p]), 0)
            self.assertEqual(orr.main(['std', '--storage', '85']), 0)


if __name__ == '__main__':
    unittest.main()
