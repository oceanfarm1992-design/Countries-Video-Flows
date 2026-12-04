import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from catch_up import STALE_MINUTES, decide  # noqa: E402


def test_starts_todays_workflow_when_its_schedule_went_silent():
    start, reason = decide("rankings", "comparison", posted=False, minutes=370, status="completed")
    assert start and "comparison" in reason


def test_leaves_it_alone_when_already_posted():
    assert decide("rankings", "comparison", posted=True, minutes=370, status="completed")[0] is False


def test_leaves_it_alone_while_it_is_running():
    assert decide("rankings", "comparison", posted=False, minutes=500, status="in_progress")[0] is False


def test_leaves_it_alone_while_its_schedule_ticks():
    assert decide("rankings", "comparison", posted=False, minutes=STALE_MINUTES - 5,
                  status="completed")[0] is False


def test_never_restarts_itself():
    assert decide("comparison", "comparison", posted=False, minutes=None, status=None)[0] is False


def test_every_post_in_the_daily_plan_has_a_workflow_to_start():
    import catch_up
    import daily_variation as dv
    plan = {dv.world_post_for(d) for d in range(dv.DAY_PLAN_START, dv.DAY_PLAN_START + 60)}
    assert plan <= set(catch_up.WORKFLOWS)
    assert catch_up.TAG_PREFIX.get("report_card") == "report"
