"""写入通道的删除硬禁：白名单之外的事件一律拒绝（离线，不连网）。"""
import pytest

from yzyx.live import WriteError, _check_event


def test_allowed_event_passes():
    _check_event("create_cell_record")


@pytest.mark.parametrize("event", [
    "delete_cell_record",
    "remove_record",
    "destroy_all",
    "drop_table",
    "DELETE_RECORD",
    "update_cell_record",   # 非删除类也不行：不在白名单
    "create_other_record",
])
def test_forbidden_events_rejected(event):
    with pytest.raises(WriteError):
        _check_event(event)
