"""Flask 端到端测试：换端出单、超限撤单、登记模板后恢复、改孔位重排。"""

import json
import tempfile
import unittest
from pathlib import Path

from app import create_app
from app import db


class WebFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "test.db"
        self.app = create_app(db_path=db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def _submit_doors(self, rows, limit):
        data = {"limit": str(limit)}
        for i, (label, h, up, low) in enumerate(rows, start=1):
            data[f"label_{i}"] = label
            data[f"height_{i}"] = str(h)
            data[f"uppers_{i}"] = up
            data[f"lowers_{i}"] = low
        return self.client.post("/doors", data=data,
                                follow_redirects=True)

    def _add_template(self, name, a, b):
        return self.client.post(
            "/templates",
            data={"name": name, "a": str(a), "b": str(b)},
            follow_redirects=True,
        )

    def _latest(self):
        run, details = db.load_latest_run(self.app)
        plan = json.loads(run["plan_json"]) if run["plan_json"] else None
        return run, details, plan

    def test_index_get_empty(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("暗铰链", resp.get_data(as_text=True))

    def test_invalid_form_shows_flash_and_no_run(self):
        resp = self._submit_doors(
            [("门1", 0, "35", "660")], limit=12)
        self.assertIn("门高", resp.get_data(as_text=True))
        self.assertIsNone(db.load_latest_run(self.app)[0])

    def test_bottom_orientation_full_flow(self):
        # H=800。门1 候选 (35,760)，门2 候选 (40,765)（镜像孔位）。
        # (35,760) 对门1 靠门顶、对门2 靠门底（换算后 (40,765)），
        # 一副模板即可覆盖。
        resp = self._submit_doors(
            [("门1", 800, "35", "760"),
             ("门2", 800, "40", "765")], limit=12)
        text = resp.get_data(as_text=True)
        self.assertIn("当前钻孔单有效", text)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 1)
        self.assertEqual(plan["new_templates"],
                         [{"seq": 1, "a": 35, "b": 760}])
        orient = {d["label"]: d["orientation"] for d in details}
        self.assertEqual(orient["门1"], "top")
        self.assertEqual(orient["门2"], "bottom")
        m2 = next(d for d in details if d["label"] == "门2")
        self.assertEqual((m2["upper_pos"], m2["lower_pos"]), (40, 765))
        # 钻孔清单与逐门说明都出现在页面上
        self.assertIn("新1", text)
        self.assertIn("靠门底", text)

    def test_over_limit_withdraws_then_register_recovers(self):
        # 三扇门各自需要不同模板 -> 最少新制 3 副
        rows = [
            ("门1", 700, "35", "660"),
            ("门2", 700, "40", "660"),
            ("门3", 700, "45", "660"),
        ]
        resp = self._submit_doors(rows, limit=2)
        text = resp.get_data(as_text=True)
        self.assertIn("超限", text)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(run["min_new"], 3)
        # 撤单不落钻孔明细；plan 仅保留分组核对信息，页面上没有钻孔清单
        self.assertEqual(details, [])
        self.assertEqual(len(plan["groups"]), 3)
        self.assertNotIn("新制模板钻孔清单", text)
        self.assertIn("旧钻孔单已撤下", text)

        # 登记一副已制模板（按原刻度），覆盖门1 -> 只需新制 2 副，恢复出单
        resp = self._add_template("T-01", 35, 660)
        text = resp.get_data(as_text=True)
        self.assertIn("恢复出单", text)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 2)
        self.assertEqual(len(plan["new_templates"]), 2)
        asg1 = next(d for d in details if d["label"] == "门1")
        self.assertEqual(asg1["is_new"], 0)
        self.assertEqual(asg1["template_id"], 1)
        self.assertIn("已制#1", text)
        # 已制模板仍在台账
        self.assertEqual(len(db.load_templates(self.app)), 1)

        # 再登记覆盖门2、门3 的已制模板 -> 无需新制
        self._add_template("T-02", 40, 660)
        self._add_template("T-03", 45, 660)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 0)
        self.assertEqual(plan["new_templates"], [])
        self.assertEqual(len(db.load_templates(self.app)), 3)

    def test_modify_positions_triggers_replan(self):
        self._submit_doors(
            [("门1", 700, "35", "660"),
             ("门2", 700, "40", "660")], limit=1)
        run, _, _ = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(run["min_new"], 2)

        # 把门2孔位改成与门1一致 -> 一副新模板即可，恢复出单
        resp = self._submit_doors(
            [("门1", 700, "35", "660"),
             ("门2", 700, "35", "660")], limit=1)
        self.assertIn("当前钻孔单有效", resp.get_data(as_text=True))
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 1)
        self.assertEqual(len(details), 2)

    def test_delete_template_can_breach_again(self):
        rows = [
            ("门1", 700, "35", "660"),
            ("门2", 700, "40", "660"),
        ]
        self._submit_doors(rows, limit=1)  # 需 2 副，超限
        self._add_template("T-01", 35, 660)  # 恢复（新制 1）
        run, _, _ = self._latest()
        self.assertEqual(run["status"], "active")

        resp = self.client.post("/templates/1/delete",
                                follow_redirects=True)
        text = resp.get_data(as_text=True)
        run, details, _ = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(run["min_new"], 2)
        self.assertEqual(details, [])
        self.assertIn("钻孔单已撤下", text)
        self.assertEqual(db.load_templates(self.app), [])

    def test_duplicate_template_name_rejected(self):
        self._add_template("T-01", 35, 660)
        resp = self._add_template("T-01", 40, 660)
        self.assertIn("登记失败", resp.get_data(as_text=True))
        self.assertEqual(len(db.load_templates(self.app)), 1)

    def test_template_pair_normalized_on_save(self):
        self._add_template("T-09", 660, 35)  # 倒序录入
        tpls = db.load_templates(self.app)
        self.assertEqual((tpls[0].a, tpls[0].b), (35, 660))

    def test_made_templates_survive_over_limit(self):
        self._add_template("T-keep", 35, 660)
        self._submit_doors(
            [("门1", 700, "35", "660"),
             ("门2", 700, "40", "660"),
             ("门3", 700, "45", "660")], limit=0)
        # 上限 0 必然超限撤单，但台账保留
        run, _, _ = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(len(db.load_templates(self.app)), 1)


class BatchFlowTest(unittest.TestCase):
    """48 扇门批量：分组、单组超 12 种撤单、增删已制模板后的恢复。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "test.db"
        self.app = create_app(db_path=db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def _submit_doors(self, rows, limit):
        data = {"limit": str(limit)}
        for i, (label, h, up, low) in enumerate(rows, start=1):
            data[f"label_{i}"] = label
            data[f"height_{i}"] = str(h)
            data[f"uppers_{i}"] = up
            data[f"lowers_{i}"] = low
        return self.client.post("/doors", data=data, follow_redirects=True)

    def _latest(self):
        run, details = db.load_latest_run(self.app)
        plan = json.loads(run["plan_json"]) if run["plan_json"] else None
        return run, details, plan

    def test_forty_eight_doors_grouped_batch(self):
        # 48 扇门 = 24 组 × 2 扇（同组两扇孔位相同，共用一副新模板）
        rows = []
        for g in range(24):
            u, low = 35 + g, 600 + g
            rows.append((f"组{g}a", 700, str(u), str(low)))
            rows.append((f"组{g}b", 700, str(u), str(low)))
        resp = self._submit_doors(rows, limit=24)
        text = resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("当前钻孔单有效", text)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 24)
        self.assertEqual(len(plan["new_templates"]), 24)
        self.assertEqual(len(plan["groups"]), 24)
        self.assertEqual(len(details), 48)
        self.assertIn("第24组", text)
        # 逐门都有靠端与实际孔位
        for d in details:
            self.assertIn(d["orientation"], ("top", "bottom"))
            self.assertIsNotNone(d["upper_pos"])
            self.assertIsNotNone(d["lower_pos"])
        # 同组两扇门共用同一新模板号
        by_group = {}
        for d in details:
            by_group.setdefault(d["group_no"], set()).add(d["new_seq"])
        self.assertTrue(all(len(seqs) == 1 for seqs in by_group.values()))

    def test_only_forty_eight_form_rows(self):
        # 首页只提供 48 行录入，空行忽略；第 49 行不会进入门批
        resp = self.client.get("/")
        self.assertEqual(resp.get_data(as_text=True).count("name=\"height_48\""), 1)
        self.assertNotIn("name=\"height_49\"",
                         resp.get_data(as_text=True))
        rows = [(f"门{i}", 700, "35", str(600 + i)) for i in range(1, 49)]
        resp = self._submit_doors(rows, limit=48)
        self.assertEqual(len(db.load_doors(self.app)), 48)

    def test_oversized_group_withdraws_and_lists_doors(self):
        # 一扇门自己就贡献 12 种（3×4），另一扇门经共用模板再引入 1 种
        rows = [
            ("门1", 700, "20, 21, 22", "600, 601, 602, 603"),
            ("门2", 700, "20, 25", "600"),
        ]
        resp = self._submit_doors(rows, limit=12)
        text = resp.get_data(as_text=True)
        self.assertIn("分组候选超限", text)
        self.assertIn("13", text)
        self.assertIn("门1", text)
        self.assertIn("门2", text)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertTrue(plan["oversized"])
        self.assertEqual(len(plan["oversized_groups"]), 1)
        self.assertEqual(plan["oversized_groups"][0]["candidate_count"], 13)
        self.assertEqual(details, [])
        self.assertNotIn("新制模板钻孔清单", text)
        # 门表仍在，上限仍为 12
        self.assertEqual(len(db.load_doors(self.app)), 2)
        self.assertEqual(run["limit_value"], 12)

    def test_register_template_recovers_oversized_batch(self):
        rows = [
            ("门1", 700, "20, 21, 22", "600, 601, 602, 603"),
            ("门2", 700, "20, 25", "600"),
        ]
        self._submit_doors(rows, limit=12)
        run, _, _ = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        # 登记已制模板吃掉该门大部分候选 -> 回落 2 种，出单
        resp = self.client.post(
            "/templates", data={"name": "T-big", "a": "22", "b": "603"},
            follow_redirects=True)
        text = resp.get_data(as_text=True)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertIn("恢复出单", text)
        self.assertFalse(plan["oversized"])
        self.assertEqual(len(details), 2)
        # 再把模板删掉 -> 重新超限撤单，门表与上限保留
        resp = self.client.post("/templates/1/delete", follow_redirects=True)
        text = resp.get_data(as_text=True)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(details, [])
        self.assertTrue(plan["oversized"])
        self.assertIn("仍撤单", text)
        self.assertEqual(len(db.load_doors(self.app)), 2)
        self.assertEqual(run["limit_value"], 12)

    def test_grouping_after_adding_and_removing_template(self):
        # 三扇门：门1 有已制可用时直配，其余两扇一组共用 1 副新模板。
        rows = [
            ("门1", 700, "35", "660"),
            ("门2", 700, "40", "660"),
            ("门3", 700, "45", "660"),
        ]
        self._submit_doors(rows, limit=2)
        run, _, _ = self._latest()
        self.assertEqual(run["status"], "withdrawn")
        self.assertEqual(run["min_new"], 3)

        self.client.post("/templates",
                         data={"name": "T1", "a": "35", "b": "660"},
                         follow_redirects=True)
        run, details, plan = self._latest()
        self.assertEqual(run["status"], "active")
        self.assertEqual(run["min_new"], 2)
        self.assertEqual(len(plan["groups"]), 2)
        labels = [g["labels"] for g in plan["groups"]]
        self.assertEqual(labels, [["门2"], ["门3"]])

        self.client.post("/templates/1/delete", follow_redirects=True)
        run, _, plan = self._latest()
        self.assertEqual(run["status"], "withdrawn")


if __name__ == "__main__":
    unittest.main()
