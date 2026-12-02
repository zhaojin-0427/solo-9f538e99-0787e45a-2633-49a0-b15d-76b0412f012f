"""solver 算法测试：含与暴力枚举（子集枚举）的对拍。"""

import itertools
import unittest

from app.solver import MAX_DOORS, MAX_POSITIONS, Door, MadeTemplate, \
    normalize_pair, orientations_for, solve, validate_door


def brute_force_min_new(doors, made):
    """穷举所有候选模板子集，求能覆盖全部门的最少新制副数。"""
    made_pairs = {(t.a, t.b) for t in made}
    candidates = set(made_pairs)
    for d in doors:
        for u in set(d.uppers):
            for low in set(d.lowers):
                if u < low:
                    candidates.add((u, low))
    candidates = sorted(candidates)
    n = len(doors)
    full = (1 << n) - 1
    best = None
    for r in range(len(candidates) + 1):
        for subset in itertools.combinations(candidates, r):
            covered = 0
            for i, d in enumerate(doors):
                if any(orientations_for(pair, d) for pair in subset):
                    covered |= 1 << i
            if covered == full:
                cost = sum(1 for p in subset if p not in made_pairs)
                best = cost if best is None else min(best, cost)
        if best is not None:
            return best
    return None


def make_door(label, h, uppers, lowers):
    return Door(label=label, height=h, uppers=tuple(uppers),
                lowers=tuple(lowers))


class TestOrientation(unittest.TestCase):
    def test_top_match(self):
        d = make_door("门1", 700, [35], [660])
        self.assertEqual(orientations_for((35, 660), d), ["top"])

    def test_bottom_flip_match(self):
        # 门高 700：刻度 (40, 665) 靠门底 -> 门顶坐标 (35, 660)
        d = make_door("门1", 700, [35], [660])
        self.assertEqual(orientations_for((40, 665), d), ["bottom"])

    def test_both_orientations(self):
        # 对称门：(35, 665) 在 700 高门上靠顶给 (35,665)，
        # 靠门底给 (35,665)，两种靠端都成立
        d = make_door("门1", 700, [35], [665])
        self.assertEqual(orientations_for((35, 665), d),
                         ["top", "bottom"])

    def test_no_match(self):
        d = make_door("门1", 700, [35], [660])
        self.assertEqual(orientations_for((36, 660), d), [])

    def test_bottom_flip_against_candidates(self):
        # 多候选位：换算后必须同时对上各自的候选集合
        d = make_door("门2", 800, [35, 40], [720, 760])
        # (40,765) 靠门底 -> (35,760)，上 35、下 760 都在候选内
        self.assertEqual(orientations_for((40, 765), d), ["bottom"])
        # (39,765) 靠门底 -> (35,761)，下孔 761 不在候选内
        self.assertEqual(orientations_for((39, 765), d), [])


class TestSolve(unittest.TestCase):
    def test_same_pair_covers_many_doors(self):
        doors = [make_door(f"门{i}", 700, [35], [660]) for i in range(3)]
        r = solve(doors, [], MAX_DOORS)
        self.assertTrue(r["feasible"])
        self.assertEqual(r["min_new"], 1)
        self.assertTrue(r["within_limit"])
        self.assertEqual(r["new_templates"],
                         [{"seq": 1, "a": 35, "b": 660}])
        self.assertTrue(all(a["orientation"] == "top"
                            for a in r["assignments"]))

    def test_distinct_pairs_one_per_door(self):
        doors = [
            make_door("门1", 700, [35], [660]),
            make_door("门2", 700, [40], [660]),
            make_door("门3", 700, [45], [660]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertEqual(r["min_new"], 3)
        self.assertEqual([t["a"] for t in r["new_templates"]],
                         [35, 40, 45])

    def test_made_template_costs_zero_and_is_chosen(self):
        doors = [
            make_door("门1", 700, [35], [660]),
            make_door("门2", 700, [40], [660]),
        ]
        made = [MadeTemplate(tid=1, name="T1", a=35, b=660)]
        r = solve(doors, made, MAX_DOORS)
        self.assertEqual(r["min_new"], 1)
        asg1 = r["assignments"][0]
        self.assertFalse(asg1["is_new"])
        self.assertEqual(asg1["template_id"], 1)
        self.assertEqual(asg1["template_name"], "T1")

    def test_limit_breach_flag(self):
        doors = [
            make_door("门1", 700, [35], [660]),
            make_door("门2", 700, [40], [660]),
            make_door("门3", 700, [45], [660]),
        ]
        r = solve(doors, [], limit=2)
        self.assertEqual(r["min_new"], 3)
        self.assertFalse(r["within_limit"])

    def test_bottom_orientation_saves_a_template(self):
        # H=800。门A 候选 (35,760)，门B 候选 (40,765)（恰为前者镜像）。
        # 一副 (35,760)：门A 靠门顶；门B 靠门底换算 (800-760,800-35)
        # = (40,765)，同样命中 -> 只需新制 1 副。
        doors = [
            make_door("门A", 800, [35], [760]),
            make_door("门B", 800, [40], [765]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertEqual(r["min_new"], 1)
        self.assertEqual(r["new_templates"],
                         [{"seq": 1, "a": 35, "b": 760}])
        asg_a, asg_b = r["assignments"]
        self.assertEqual(asg_a["orientation"], "top")
        self.assertEqual((asg_a["upper_pos"], asg_a["lower_pos"]),
                         (35, 760))
        self.assertEqual(asg_b["orientation"], "bottom")
        self.assertEqual((asg_b["upper_pos"], asg_b["lower_pos"]),
                         (40, 765))

    def test_assignments_always_hit_candidates(self):
        doors = [
            make_door("A", 600, [30, 35], [520, 560]),
            make_door("B", 750, [35, 40], [680, 710]),
            make_door("C", 900, [40], [820]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertTrue(r["feasible"])
        for i, d in enumerate(doors):
            asg = r["assignments"][i]
            self.assertIn(asg["upper_pos"], d.uppers)
            self.assertIn(asg["lower_pos"], d.lowers)
            if asg["orientation"] == "top":
                self.assertEqual((asg["upper_pos"], asg["lower_pos"]),
                                 (asg["a"], asg["b"]))
            else:
                self.assertEqual(
                    (asg["upper_pos"], asg["lower_pos"]),
                    (d.height - asg["b"], d.height - asg["a"]))

    def test_brute_force_cross_check_random_like(self):
        doors = [
            make_door("A", 700, [35, 40], [600, 660]),
            make_door("B", 700, [35], [665]),
            make_door("C", 800, [40, 45], [720, 760]),
            make_door("D", 800, [35], [760]),
        ]
        made = [MadeTemplate(tid=7, name="T7", a=35, b=665)]
        r = solve(doors, made, MAX_DOORS)
        self.assertEqual(r["min_new"], brute_force_min_new(doors, made))

    def test_brute_force_cross_check_more_cases(self):
        cases = [
            ([make_door("a", 600, [30], [500]),
              make_door("b", 600, [30], [510])], []),
            ([make_door("a", 700, [35, 50], [600, 660]),
              make_door("b", 700, [35, 50], [600, 665]),
              make_door("c", 700, [40], [660])],
             [MadeTemplate(1, "m", 40, 660)]),
            ([make_door(str(i), 500 + i * 10, [35], [400 + i])
              for i in range(5)],
             [MadeTemplate(2, "m2", 35, 402)]),
        ]
        for doors, made in cases:
            r = solve(doors, made, MAX_DOORS)
            self.assertEqual(r["min_new"], brute_force_min_new(doors, made))

    def test_twelve_candidates_perf(self):
        # 12 扇门、每扇 1 个上/下候选 -> 单组恰 12 种候选，指数枚举边界内
        doors = [make_door(f"d{i}", 600 + i, [35 + i], [500 + i])
                 for i in range(12)]
        r = solve(doors, [], MAX_DOORS)
        self.assertTrue(r["feasible"])
        self.assertFalse(r["oversized"])
        self.assertEqual(r["min_new"], brute_force_min_new(doors, []))


class TestBatchGrouping(unittest.TestCase):
    """批量排单：已制直配、共用模板分组、同型合并、单组 12 种上限。"""

    def test_made_doors_are_excluded_but_feed_candidates(self):
        # 门1 可用已制 (35,660) 直配后不再进入新制求解；门2 单独新制 1 副。
        doors = [
            make_door("门1", 700, [35], [660]),
            make_door("门2", 700, [40], [660]),
        ]
        made = [MadeTemplate(tid=1, name="T1", a=35, b=660)]
        r = solve(doors, made, MAX_DOORS)
        self.assertEqual(r["min_new"], 1)
        self.assertTrue(r["assignments"][0]["template_id"] == 1)
        self.assertFalse(r["assignments"][0]["is_new"])
        self.assertTrue(r["assignments"][1]["is_new"])
        self.assertEqual(r["assignments"][1]["group_index"], 1)
        self.assertEqual(r["assignments"][0]["group_index"], None)

    def test_made_doors_candidates_enable_sharing(self):
        # 已制门（直配）与新制门共用同一刻度来源：
        # 门A、门B 可用同一副新模板 (35,760)；门M 由已制模板直配但仍参与候选。
        doors = [
            make_door("门M", 800, [35], [760]),
            make_door("门A", 800, [35], [760]),
            make_door("门B", 700, [35], [660]),
        ]
        made = [MadeTemplate(tid=1, name="T1", a=35, b=760)]
        r = solve(doors, made, MAX_DOORS)
        # 门M、门A 都用已制；门B 新制 1 副
        self.assertEqual(r["min_new"], 1)
        self.assertEqual([a["is_new"] for a in r["assignments"]],
                         [False, False, True])

    def test_made_door_supplies_new_candidate(self):
        # 已制门（直配）仍参与生成新制候选：门M 的孔位组合 (37,758)
        # 让门N 靠门底多出一种可用新模板；若候选只取自新制门，门N 只剩
        # (42,763)。
        M = make_door("门M", 800, [37, 40], [758, 765])
        N = make_door("门N", 800, [42], [763])
        made = [MadeTemplate(tid=1, name="T1", a=40, b=765)]
        r = solve([M, N], made, MAX_DOORS)
        self.assertFalse(r["assignments"][0]["is_new"])
        self.assertEqual(r["min_new"], 1)
        self.assertEqual(r["new_templates"], [{"seq": 1, "a": 37, "b": 758}])
        # 门N 的候选含由门M 贡献的 (37,758)，不含只由自己生成的 (42,763) 之外...
        cands = {(c["a"], c["b"]) for c in r["groups"][0]["candidates"]}
        self.assertEqual(cands, {(37, 758), (42, 763)})
        asg_n = r["assignments"][1]
        self.assertTrue(asg_n["is_new"])
        self.assertEqual(asg_n["orientation"], "bottom")
        self.assertEqual((asg_n["upper_pos"], asg_n["lower_pos"]), (42, 763))
        # 只用 N 自己时候选仅 (42,763)，说明已制门确实补充了候选来源
        solo = solve([N], [], MAX_DOORS)
        solo_cands = {(c["a"], c["b"]) for c in solo["groups"][0]["candidates"]}
        self.assertEqual(solo_cands, {(42, 763)})

    def test_share_one_new_template_and_indirect_grouping(self):
        # 门A/门C 可用 {p1,p2}，门B 只有 {p2}：经 p2 间接相连 -> 同组，
        # 一副 p1 即可覆盖三扇门（门B 靠门底换算 (40,665)）。
        doors = [
            make_door("门A", 700, [35, 40], [660, 665]),
            make_door("门B", 700, [40], [665]),
            make_door("门C", 700, [35, 40], [660, 665]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertEqual(r["min_new"], 1)
        self.assertEqual(len(r["groups"]), 1)
        self.assertEqual(r["groups"][0]["labels"], ["门A", "门B", "门C"])
        self.assertEqual(r["new_templates"], [{"seq": 1, "a": 35, "b": 660}])
        self.assertEqual(r["assignments"][1]["orientation"], "bottom")
        self.assertEqual((r["assignments"][1]["upper_pos"],
                          r["assignments"][1]["lower_pos"]), (40, 665))
        for asg in r["assignments"]:
            self.assertEqual(asg["group_index"], 1)
            self.assertEqual(asg["new_seq"], 1)

    def test_identical_usable_sets_counted_once(self):
        # 门1、门3 可用模板集合完全相同 -> 求解时合并为一种；门2 是另一种。
        doors = [
            make_door("门1", 700, [35, 40], [660, 665]),
            make_door("门2", 700, [40], [665]),
            make_door("门3", 700, [35, 40], [660, 665]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertEqual(len(r["groups"]), 1)
        self.assertEqual(r["min_new"], 1)
        self.assertEqual(r["groups"][0]["type_count"], 2)
        self.assertEqual(r["groups"][0]["type_groups"],
                         [["门1", "门3"], ["门2"]])
        seqs = [a["new_seq"] for a in r["assignments"]]
        self.assertEqual(len(set(seqs)), 1)

    def test_group_candidate_cap_and_oversized_report(self):
        # 一组 13 种候选（门1 12 种 + 门2 经共用模板间接相连再加 1 种）
        # -> 超过 12，整批撤单并列出该组门
        doors = [
            make_door("门1", 700, [20, 21, 22], [600, 601, 602, 603]),
            make_door("门2", 700, [20, 25], [600]),
        ]
        r = solve(doors, [], MAX_DOORS)
        self.assertTrue(r["oversized"])
        self.assertFalse(r["feasible"])
        self.assertIsNone(r["min_new"])
        self.assertFalse(r["within_limit"])
        self.assertEqual(len(r["oversized_groups"]), 1)
        g = r["oversized_groups"][0]
        self.assertEqual(g["candidate_count"], 13)
        self.assertEqual(g["labels"], ["门1", "门2"])
        self.assertEqual(r["assignments"], [None, None])

    def test_oversized_only_offending_group_reported(self):
        # 两组：小组 1 种、大组 13 种 -> 只报大组，且不做跨组组合
        small = [make_door("小1", 700, [35], [660])]
        big = [
            make_door("大1", 700, [20, 21, 22], [600, 601, 602, 603]),
            make_door("大2", 700, [20, 25], [600]),
        ]
        r = solve(small + big, [], MAX_DOORS)
        self.assertTrue(r["oversized"])
        self.assertEqual(len(r["oversized_groups"]), 1)
        g = r["oversized_groups"][0]
        self.assertEqual(g["candidate_count"], 13)
        self.assertEqual(g["labels"], ["大1", "大2"])
        self.assertEqual(len(r["groups"]), 2)
        self.assertEqual(r["groups"][0]["min_new"], 1)  # 小组仍先解出
        self.assertEqual(r["groups"][1]["oversized"], True)

    def test_forty_eight_doors_total_and_groups(self):
        # 48 扇门、24 组、每组 2 扇：整批最少 24 副，分组独立求解
        doors = []
        for g in range(24):
            u, low = 35 + g, 600 + g
            doors.append(make_door(f"组{g}a", 700, [u], [low]))
            doors.append(make_door(f"组{g}b", 700, [u], [low]))
        r = solve(doors, [], MAX_DOORS)
        self.assertFalse(r["oversized"])
        self.assertEqual(len(r["groups"]), 24)
        self.assertEqual(r["min_new"], 24)
        self.assertEqual(len(r["new_templates"]), 24)
        # 每组两扇门共用同一副新模板，但仍逐门给出靠端与实际孔位
        for group in r["groups"]:
            idx = group["door_indices"]
            self.assertEqual(len(idx), 2)
            self.assertEqual(r["assignments"][idx[0]]["new_seq"],
                             r["assignments"][idx[1]]["new_seq"])
            self.assertEqual(r["assignments"][idx[0]]["orientation"], "top")
        self.assertEqual(len(r["assignments"]), 48)

    def test_limit_judged_on_whole_batch(self):
        # 各小组独立求最少副数后求和，再与整批上限比较
        doors = [make_door(f"门{i}", 700, [30 + i], [600 + i])
                 for i in range(3)]
        r = solve(doors, [], limit=2)
        self.assertEqual(r["min_new"], 3)
        self.assertFalse(r["within_limit"])
        r = solve(doors, [], limit=3)
        self.assertTrue(r["within_limit"])


class TestValidation(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_door(700, [35, 40], [660]), [])

    def test_bad_height_and_count(self):
        errs = validate_door(0, [35], [660])
        self.assertTrue(any("门高" in e for e in errs))
        errs = validate_door(700, list(range(1, MAX_POSITIONS + 2)), [660])
        self.assertTrue(any("最多" in e for e in errs))

    def test_empty_positions(self):
        errs = validate_door(700, [], [660])
        self.assertTrue(any("至少" in e for e in errs))

    def test_duplicate_and_range(self):
        errs = validate_door(700, [35, 35], [700])
        self.assertTrue(any("重复" in e for e in errs))
        self.assertTrue(any("范围" in e for e in errs))

    def test_upper_must_be_below_lower(self):
        errs = validate_door(700, [35, 100], [90, 660])
        self.assertTrue(any("上杯孔位必须全部小于" in e for e in errs))

    def test_normalize_pair(self):
        self.assertEqual(normalize_pair(660, 35), (35, 660))


if __name__ == "__main__":
    unittest.main()
