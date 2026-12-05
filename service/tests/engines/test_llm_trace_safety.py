"""R2-7：复述 trace 文件名身份与无上下文唯一性。"""

from __future__ import annotations

from dramaclip.engines import llm_trace


def test_trace_filename_uses_context_identity_and_trace_id() -> None:
    with llm_trace.trace_context(
        job_id="job-1",
        angle="逆袭/绑架",
        variant_index=3,
        trace_id="trace-abc",
    ):
        name = llm_trace.trace_filename("retell", round_index=2)

    assert name == "retell_job-1_逆袭_绑架_3_r2_trace-abc.json"


def test_trace_filename_without_context_is_unique() -> None:
    first = llm_trace.trace_filename("retell", round_index=1)
    second = llm_trace.trace_filename("retell", round_index=1)

    assert first != second
    assert first.startswith("retell_job_angle_0_r1_")
    assert second.startswith("retell_job_angle_0_r1_")
