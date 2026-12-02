"""暗铰链杯孔钻孔模板规划 —— 纯计算模块（不依赖 Flask）。

业务约定
--------
* 门高 H、孔位均为整毫米；门上孔位一律从门顶起量，取值 1..H-1。
* 一副模板有两个孔，刻度记为 (a, b) 且 a < b，刻度从靠模端起量。
* 整副模板可靠门顶或靠门底放置：
    - 靠门顶：两孔在门上的坐标就是 (a, b)（a 为上杯孔，b 为下杯孔）；
    - 靠门底：门顶坐标换算为 (H-b, H-a)。
* 模板适用于某扇门，当且仅当某一靠端下两孔换算后 **同时** 落入该门
  上杯孔、下杯孔各自的候选位置集合。
* 已制模板存原刻度，使用成本为 0；未制作过的 (a, b) 每副成本为 1。

批量排单
--------
* 一批最多 ``MAX_DOORS`` 扇门。
* 能用已制模板覆盖的门先直接分配（成本 0），不再进入新制求解；但生成
  新制模板候选时仍会采集 **所有门**（含这些门）的孔位组合，供其余门
  换端共用。
* 剩下需要新模板的门中，凡是可以共用同一副新模板的（直接或间接相连）
  归为同一组；组内可用新模板种类超过 ``MAX_GROUP_TEMPLATES`` 时整批
  撤单并列出该组门。
* 组内可用新模板集合完全相同的门，求解时合并为一种，仅按一种门计算；
  出单时仍逐门输出靠端与换算后的实际孔位。
* 指数级枚举只发生在单组内部（组内候选模板 <= 12 种，子集枚举 <= 2^12），
  各组分别求解后求和，避免跨组组合爆炸。
"""

import itertools
from collections import defaultdict
from dataclasses import dataclass

TOP = "top"
BOTTOM = "bottom"

# 一批最多录入的门数
MAX_DOORS = 48
# 单组内允许的新制模板候选种类上限（指数枚举边界）
MAX_GROUP_TEMPLATES = 12
# 每扇门每类杯孔的候选位上限
MAX_POSITIONS = 8
MAX_HEIGHT = 3000

# 未填写过上限时的默认值
DEFAULT_LIMIT = MAX_GROUP_TEMPLATES


@dataclass(frozen=True)
class Door:
    label: str
    height: int
    uppers: tuple
    lowers: tuple


@dataclass(frozen=True)
class MadeTemplate:
    tid: int
    name: str
    a: int
    b: int


def normalize_pair(a, b):
    """模板两孔按刻度从小到大规整为 (a, b)，a < b。"""
    a, b = int(a), int(b)
    return (a, b) if a < b else (b, a)


def orientations_for(pair, door):
    """返回模板 pair 对门 door 可用的靠端列表（靠门顶优先排序）。"""
    a, b = pair
    upper_set = set(door.uppers)
    lower_set = set(door.lowers)
    result = []
    if a in upper_set and b in lower_set:
        result.append(TOP)
    if door.height - b in upper_set and door.height - a in lower_set:
        result.append(BOTTOM)
    return result


def validate_door(height, uppers, lowers):
    """校验一扇门的录入数据，返回错误信息列表（空列表表示通过）。"""
    errors = []

    if not isinstance(height, int) or isinstance(height, bool):
        errors.append("门高必须是整数毫米")
        return errors
    if not (1 <= height <= MAX_HEIGHT):
        errors.append(f"门高须在 1..{MAX_HEIGHT} 毫米之间")

    for name, positions in (("上杯孔", uppers), ("下杯孔", lowers)):
        if not positions:
            errors.append(f"{name}候选位至少填写 1 个")
            continue
        if len(positions) > MAX_POSITIONS:
            errors.append(f"{name}候选位最多 {MAX_POSITIONS} 个，当前 {len(positions)} 个")
        if len(set(positions)) != len(positions):
            errors.append(f"{name}候选位存在重复孔位")
        for p in positions:
            if not isinstance(p, int) or isinstance(p, bool):
                errors.append(f"{name}孔位必须是整数毫米")
            elif not (1 <= p < height):
                errors.append(f"{name}孔位 {p} 超出有效范围 1..{height - 1}")

    if uppers and lowers and not errors:
        if max(uppers) >= min(lowers):
            errors.append("上杯孔位必须全部小于下杯孔位（上孔在上、下孔在下）")
    return errors


def _orientation_positions(pair, door, orientation):
    if orientation == TOP:
        return pair
    return (door.height - pair[1], door.height - pair[0])


def _assignment(door_index, pair, orientation, door, tpl=None,
                new_seq=None, group_index=None):
    upper_pos, lower_pos = _orientation_positions(pair, door, orientation)
    return {
        "door_index": door_index,
        "a": pair[0],
        "b": pair[1],
        "orientation": orientation,
        "upper_pos": upper_pos,
        "lower_pos": lower_pos,
        "is_new": tpl is None,
        "template_id": tpl.tid if tpl else None,
        "template_name": tpl.name if tpl else None,
        "new_seq": new_seq,
        "group_index": group_index,
    }


def _top_pairs(door):
    """该门按「靠门顶」可生成的模板刻度组合（未去重、未过滤已制）。"""
    return {
        (u, low)
        for u in set(door.uppers)
        for low in set(door.lowers)
        if u < low
    }


def _usable_new_pairs(door, new_universe):
    """该门可用的新制模板集合。

    可用的模板只可能来自本门自己的「上×下」组合（靠门顶），或这些组合
    的镜像 (H-b, H-a)（靠门底）。是否作为新模板候选，还要求该刻度组合
    确实由批内某扇门（含已由已制模板覆盖的门）生成，即落在
    ``new_universe`` 中。
    """
    H = door.height
    result = set()
    for u in set(door.uppers):
        for low in set(door.lowers):
            if u >= low:
                continue
            top_pair = (u, low)
            if top_pair in new_universe:
                result.add(top_pair)
            bottom_pair = (H - low, H - u)
            if bottom_pair in new_universe:
                result.add(bottom_pair)
    return frozenset(result)


def _find(parent, x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _union(parent, a, b):
    ra, rb = _find(parent, a), _find(parent, b)
    if ra != rb:
        parent[rb] = ra


def _min_cover(candidates, type_sets):
    """组内最小覆盖：枚举候选模板子集（<= 12，2^12）。"""
    full = (1 << len(type_sets)) - 1
    cover = []
    for pair in candidates:
        mask = 0
        for ti, (usable, _indices) in enumerate(type_sets):
            if pair in usable:
                mask |= 1 << ti
        cover.append(mask)

    for r in range(len(candidates) + 1):
        for combo in itertools.combinations(range(len(candidates)), r):
            mask = 0
            for ci in combo:
                mask |= cover[ci]
            if mask == full:
                return [candidates[ci] for ci in combo]
    return None


def solve(doors, made_templates, limit):
    """求整批最少新制模板数与逐门分配。

    参数
    ----
    doors: list[Door]，最多 ``MAX_DOORS`` 扇
    made_templates: list[MadeTemplate]，已制模板（原刻度）
    limit: int，本批允许新制模板的上限

    返回 dict，关键字段：
      feasible       是否可在规则内求得完整方案（有组超 12 种时为 False）
      oversized      是否存在单组可用新模板候选超过 12 种
      oversized_groups 超限组摘要（含门编号）
      groups         分组明细 [{index, labels, candidate_count, min_new, ...}]
      min_new        整批最少需新制副数（超 12 种组存在时为 None）
      within_limit   min_new 不超过填写上限
      new_templates  新模板钻孔清单 [{seq, a, b}]（超限时仍给出，便于核对）
      assignments    逐门分配（含靠端、换算后实际孔位、所属组）
      selected       本方案选用的全部模板（含已制）
    """
    n = len(doors)
    made_pairs = {(tpl.a, tpl.b) for tpl in made_templates}

    result = {
        "feasible": True,
        "limit": limit,
        "min_new": 0,
        "within_limit": True,
        "oversized": False,
        "oversized_groups": [],
        "groups": [],
        "new_templates": [],
        "assignments": [None] * n,
        "selected": [],
    }
    if n == 0:
        return result
    if n > MAX_DOORS:
        # 视图层已拦截；纯函数入口也不做超大批求解
        result.update({"feasible": False, "within_limit": False})
        return result

    # 1) 能用已制模板的门直接分配（成本 0）
    assignments = [None] * n
    made_assigned = [False] * n
    used_made = {}
    for i, door in enumerate(doors):
        options = []
        for tpl in made_templates:
            opts = orientations_for((tpl.a, tpl.b), door)
            if opts:
                options.append((tpl, opts))
        if not options:
            continue
        options.sort(key=lambda item: (item[0].a, item[0].b, item[0].tid))
        tpl, opts = options[0]
        orientation = TOP if TOP in opts else BOTTOM
        assignments[i] = _assignment(i, (tpl.a, tpl.b), orientation, door,
                                     tpl=tpl)
        made_assigned[i] = True
        used_made[tpl.tid] = tpl

    remaining = [i for i in range(n) if not made_assigned[i]]

    # 2) 新制模板候选来源：所有门（含已直配门）的「上×下」组合，去掉已制
    top_pairs = set()
    for door in doors:
        top_pairs |= _top_pairs(door)
    new_universe = top_pairs - made_pairs

    usable = {i: _usable_new_pairs(doors[i], new_universe)
              for i in remaining}

    # 3) 能共用新模板的门并查集分组（间接相连同组）
    parent = {i: i for i in remaining}
    pair_to_doors = defaultdict(list)
    for i in remaining:
        for pair in usable[i]:
            pair_to_doors[pair].append(i)
    for door_list in pair_to_doors.values():
        for other in door_list[1:]:
            _union(parent, door_list[0], other)

    components = defaultdict(list)
    for i in remaining:
        components[_find(parent, i)].append(i)

    groups = []
    group_seq = 0
    oversized = False
    all_solved = True

    # 按组内最小门序号稳定排序
    for members in sorted(components.values(), key=min):
        members = sorted(members)
        group_seq += 1
        candidates = sorted(set().union(*(usable[i] for i in members)))
        labels = [doors[i].label for i in members]
        group = {
            "index": group_seq,
            "door_indices": members,
            "labels": labels,
            "candidate_count": len(candidates),
            "candidates": [
                {"a": pair[0], "b": pair[1]} for pair in candidates
            ],
            "oversized": False,
            "min_new": None,
            "new_pairs": [],
            "new_templates": [],
        }

        if len(candidates) > MAX_GROUP_TEMPLATES:
            # 单组候选种类超过 12：不做指数枚举，整批撤单并列出该组门
            group["oversized"] = True
            oversized = True
            all_solved = False
            groups.append(group)
            continue

        # 可用新模板集合完全相同的门合并为一种，求解只算一种
        type_map = defaultdict(list)
        for i in members:
            type_map[usable[i]].append(i)
        type_sets = sorted(type_map.items(),
                           key=lambda item: min(item[1]))
        group["type_count"] = len(type_sets)
        group["type_groups"] = [
            [doors[i].label for i in sorted(indices)]
            for _usable_set, indices in type_sets
        ]

        chosen = _min_cover(candidates, type_sets)
        if chosen is None:
            # 理论上不会发生：每扇门自己的上×下组合总能覆盖自己
            group["unsolvable"] = True
            all_solved = False
            groups.append(group)
            continue

        group["min_new"] = len(chosen)
        group["new_pairs"] = chosen
        groups.append(group)

    # 4) 统一编号新模板（按刻度排序，保证确定性）
    chosen_pairs = sorted({pair for group in groups
                           for pair in group["new_pairs"]})
    seq_map = {pair: seq for seq, pair in enumerate(chosen_pairs, start=1)}
    new_templates = [
        {"seq": seq, "a": pair[0], "b": pair[1]}
        for pair, seq in sorted(seq_map.items(), key=lambda item: item[1])
    ]
    for group in groups:
        group["new_templates"] = [
            {"seq": seq_map[pair], "a": pair[0], "b": pair[1]}
            for pair in sorted(group["new_pairs"])
        ]

    # 5) 逐门分配新模板：每个门都注明靠端与换算后的实际孔位
    for group in groups:
        for pair in sorted(group["new_pairs"]):
            seq = seq_map[pair]
            for i in group["door_indices"]:
                if assignments[i] is not None:
                    continue
                opts = orientations_for(pair, doors[i])
                if not opts:
                    continue
                orientation = TOP if TOP in opts else BOTTOM
                assignments[i] = _assignment(
                    i, pair, orientation, doors[i], tpl=None,
                    new_seq=seq, group_index=group["index"])

    if any(asg is None for asg in assignments):
        all_solved = False

    # 6) 汇总
    min_new = (sum(group["min_new"] for group in groups)
               if all_solved and not oversized else None)

    selected = []
    for tpl in sorted(used_made.values(), key=lambda t: (t.a, t.b, t.tid)):
        selected.append({
            "a": tpl.a, "b": tpl.b, "is_new": False,
            "template_id": tpl.tid, "template_name": tpl.name,
        })
    for pair in chosen_pairs:
        selected.append({
            "a": pair[0], "b": pair[1], "is_new": True,
            "template_id": None, "template_name": None,
        })

    result.update({
        "feasible": all_solved and not oversized,
        "min_new": min_new,
        "within_limit": min_new is not None and min_new <= limit,
        "oversized": oversized,
        "oversized_groups": [
            {
                "index": group["index"],
                "labels": group["labels"],
                "candidate_count": group["candidate_count"],
            }
            for group in groups if group["oversized"]
        ],
        "groups": groups,
        "new_templates": new_templates,
        "assignments": assignments,
        "selected": selected,
    })
    return result
