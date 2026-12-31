"""渠道检测的纯逻辑：实时探测结果与本地账户映射缓存的比对与刷新。

实时探测本身（打开新增记录弹窗看表单形态）在
``scripts/account_map.py`` 的 ``probe_form``，经
``scripts/abook_channels.py`` 暴露为 CLI / MCP 只读接口；
本模块只做可离线测的比对、条目刷新与别名维护，不连站点、
不读写文件。

缓存条目形状（data/account_map.json 的 accounts[aid]）：
``{name, kind, channels, currency, cell_id, verified_at}``，
其中 kind 为 total（单金额）/ composition（多渠道）/
contribution（缴存类，本地标注，探测表单只会回 total，
刷新时不得覆盖掉）。
"""
from __future__ import annotations


def compare_cached(cached: dict | None, live: dict) -> dict:
    """比对缓存条目与实时探测结果，返回 stale 与逐字段差异。

    cached 为 None（缓存里没有这个账户）时 stale=True，
    diff 记 ``{"cached": None}``。缴存类账户的 kind 是本地
    标注、探测回 total 属正常，不算过期（channels 仍比对）。
    """
    if not cached:
        return {"stale": True, "diff": {"cached": None}}
    diff = {}
    cached_kind = cached.get("kind")
    if cached_kind != "contribution" and cached_kind != live.get("kind"):
        diff["kind"] = {"cached": cached_kind, "live": live.get("kind")}
    if list(cached.get("channels") or []) != list(live.get("channels") or []):
        diff["channels"] = {
            "cached": list(cached.get("channels") or []),
            "live": list(live.get("channels") or []),
        }
    cached_cur = cached.get("currency")
    live_cur = live.get("currency")
    if cached_cur and live_cur and cached_cur != live_cur:
        diff["currency"] = {"cached": cached_cur, "live": live_cur}
    return {"stale": bool(diff), "diff": diff}


def refreshed_entry(cached: dict | None, live: dict, today: str,
                    name: str | None = None) -> dict:
    """用实时探测结果生成刷新后的缓存条目。

    保留缓存里的 name / cell_id（探测拿不到这两项）；
    name 参数仅在新建条目时兜底。缴存类 kind 保留不覆盖。
    """
    cached = cached or {}
    kind = live.get("kind")
    if cached.get("kind") == "contribution":
        kind = "contribution"
    return {
        "name": cached.get("name") or name,
        "kind": kind,
        "channels": list(live.get("channels") or []),
        "currency": live.get("currency") or cached.get("currency") or "¥",
        "cell_id": cached.get("cell_id"),
        "verified_at": today,
    }


def updated_aliases(aliases: dict | None, aid: str, channels: list) -> dict:
    """重建某账户的渠道别名：删掉指向该账户的旧别名，再按新渠道写入。

    指向其他账户的别名原样保留；新渠道名若与他人别名撞名，
    以本次刷新为准（渠道名在站内本应唯一对应一个账户）。
    """
    out = {k: v for k, v in (aliases or {}).items() if v != aid}
    for ch in channels or []:
        out[ch] = aid
    return out


def format_channels(result: dict) -> str:
    """把 abook_channels 的结果 dict 渲染成人类可读文本。"""
    label = result.get("name") or result.get("account")
    lines = [f"账户: {label}（{result.get('account')}）"]
    kind = result.get("kind")
    channels = result.get("channels") or []
    if kind == "composition":
        lines.append(f"形态: composition 多渠道（{len(channels)} 个）")
        for i, ch in enumerate(channels, 1):
            lines.append(f"  {i}. {ch}")
    elif kind == "contribution":
        lines.append("形态: contribution 缴存类（本地标注）")
    else:
        lines.append("形态: total 单金额（无渠道）")
    if result.get("currency"):
        lines.append(f"币种: {result['currency']}")
    cached = result.get("cached")
    if cached is None:
        lines.append("缓存: 无此账户条目")
    elif result.get("stale"):
        lines.append(
            f"缓存: 已过期（缓存 kind={cached.get('kind')} "
            f"channels={cached.get('channels')}，"
            f"verified_at={cached.get('verified_at')}）")
    else:
        lines.append(f"缓存: 与实时一致（verified_at={cached.get('verified_at')}）")
    if result.get("refreshed"):
        lines.append("已按实时结果刷新本地缓存 data/account_map.json。")
    elif result.get("stale"):
        lines.append("加 --refresh 可把实时结果写回本地缓存。")
    return "\n".join(lines)


# ---- 渠道增删的纯逻辑（2026-12-31 实证机制）----
# 站点无删/加渠道按钮；编辑最新 TOTAL_ASSETS 快照时省略某渠道行保存，
# 该渠道即从账户级名单删除（实测）；对称地在 composition
# 里带上新渠道行保存即可新增渠道（实测；--dry-run 只走
# validate_form 不保存）。以下函数只做计划与护栏，不连站点。
from decimal import Decimal, InvalidOperation


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value).replace(",", ""))
    except InvalidOperation as e:
        raise ValueError(f"金额无法解析: {value!r}") from e


def parse_composition_fields(before: dict) -> list:
    """从编辑弹窗当前值 dict 解析 [(渠道名, 金额字符串), ...]（按下标）。"""
    import re
    rows = {}
    for k, v in (before or {}).items():
        m = re.fullmatch(
            r"create_record\[composition\]\[(\d+)\]\[(assets_name|assets_amount)\]", k)
        if m:
            rows.setdefault(int(m.group(1)), {})[m.group(2)] = v
    out = []
    for i in sorted(rows):
        name = rows[i].get("assets_name")
        if name:
            out.append((name, rows[i].get("assets_amount", "")))
    return out


def composition_fields(pairs: list) -> dict:
    """[(渠道名, 金额), ...] -> 表单扁平字段（下标从 0 重排）。"""
    fields = {}
    for i, (name, amount) in enumerate(pairs):
        fields[f"create_record[composition][{i}][assets_name]"] = name
        fields[f"create_record[composition][{i}][assets_amount]"] = str(amount)
    return fields


def plan_delete_channel(pairs: list, target: str) -> dict:
    """计划删除渠道：目标须存在、金额须为 0、删后至少剩 1 个渠道。

    金额非 0 时拒绝——省略该行会改变快照合计，属于改账不是删渠道，
    须先把金额挪到其他渠道（或清零）再删。
    """
    names = [n for n, _ in pairs]
    if target not in names:
        raise ValueError(f"渠道不存在: {target}（现有: {names}）")
    amount = dict(pairs)[target]
    if _dec(amount) != 0:
        raise ValueError(
            f"渠道 {target} 金额为 {amount}，非 0 拒绝删除；"
            "先把金额挪走/清零再删")
    remaining = [(n, a) for n, a in pairs if n != target]
    if not remaining:
        raise ValueError("删后无渠道剩余，拒绝（单渠道账户请走 App 处理）")
    return {"target": target, "before": list(pairs), "after": remaining,
            "total": str(sum((_dec(a) for _, a in pairs), Decimal(0)))}


def plan_add_channel(current_pairs: list, current_total, target: str,
                     new_pairs: list) -> dict:
    """计划新增渠道：new_pairs 为保存后的完整渠道拆分。

    护栏：新拆分须恰好包含 target 一个新名（已有渠道一个不能少）、
    名称不重复、合计与当前快照合计（或单金额 total）严格相等——
    加渠道只改拆分、不改总账。单金额账户转多渠道时 new_pairs 至少 2 行。
    """
    if not target or not target.strip():
        raise ValueError("新渠道名为空")
    new_names = [n for n, _ in new_pairs]
    if len(new_names) != len(set(new_names)):
        raise ValueError(f"新拆分渠道名重复: {new_names}")
    if target not in new_names:
        raise ValueError(f"新拆分里没有新渠道 {target}: {new_names}")
    old_names = [n for n, _ in current_pairs]
    if target in old_names:
        raise ValueError(f"渠道已存在: {target}（现有: {old_names}）")
    missing = [n for n in old_names if n not in new_names]
    if missing:
        raise ValueError(f"新拆分缺了已有渠道 {missing}，加渠道不能顺带删渠道")
    # 单金额转多渠道时旧渠道名本不存在，新拆分里除 target 外的名字
    # 是原金额的承接行，不算多加；已有 composition 时才限制一次一个。
    extra = ([n for n in new_names if n not in old_names and n != target]
             if old_names else [])
    if extra:
        raise ValueError(f"一次只加一个渠道，多出的新名: {extra}")
    if not old_names and len(new_pairs) < 2:
        raise ValueError("单金额账户转多渠道至少需要 2 行拆分")
    if current_pairs:
        cur_total = sum((_dec(a) for _, a in current_pairs), Decimal(0))
    elif current_total is not None:
        cur_total = _dec(current_total)
    else:
        raise ValueError("当前快照既无 composition 也无 total_amount，无法核对合计")
    new_total = sum((_dec(a) for _, a in new_pairs), Decimal(0))
    if new_total != cur_total:
        raise ValueError(
            f"新拆分合计 {new_total} 与当前快照合计 {cur_total} 不等，拒绝")
    return {"target": target, "before": list(current_pairs),
            "before_total": str(cur_total), "after": list(new_pairs),
            "total": str(new_total)}


def parse_modal_composition(msgs) -> list:
    """从编辑弹窗 LiveView diff 解析 composition 行 [(渠道名, 金额), ...]。

    弹窗 diff 里渠道行形状（2026-12-31 实测）：
    ["渠道名", "下标", ' value="渠道名"', "下标", "下标", "下标",
     ' value="金额"']，_modal_values 的 name/value 邻近解析拿不到
    这种分片字段，故单独解析。msgs 可为原始消息结构或其 JSON 文本。
    """
    import json as _json
    import re
    s = msgs if isinstance(msgs, str) else _json.dumps(msgs, ensure_ascii=False)
    rows = {}
    for m in re.finditer(
            r'\["([^"\[\]]{1,30})", "(\d+)", " value=\\"[^"]*\\"", '
            r'"\d+", "\d+", "\d+", " value=\\"([\d.,]*)\\""\]', s):
        rows.setdefault(int(m.group(2)), (m.group(1), m.group(3)))
    return [rows[i] for i in sorted(rows)]
