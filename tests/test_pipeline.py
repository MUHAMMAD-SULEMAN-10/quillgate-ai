import asyncio
import json

import pytest

from app import agents, redact, storage
from app.agents import ApprovalBroker, Upload, run_research, split_claims, parse_verdict
from app.auth import Session
from app.errors import CloudUnavailable, ModelNotFound

DOC = Upload("notes.txt", "Solar panels convert sunlight into electricity using photovoltaic cells.\n\n"
                          "Efficiency of modern panels is around twenty percent in typical conditions.")


def session():
    from cryptography.fernet import Fernet
    return Session("u-test", "t@example.com", Fernet.generate_key(), float("inf"))


def parse(raw: list[str]) -> list[tuple[str, dict]]:
    out = []
    for chunk in raw:
        ev = chunk.split("\n")[0].removeprefix("event: ")
        out.append((ev, json.loads(chunk.split("\n")[1].removeprefix("data: "))))
    return out


async def collect(gen, on_event=None):
    events = []
    async for chunk in gen:
        events.append(chunk)
        if on_event:
            on_event(parse([chunk])[0])
    return parse(events)


def names(events):
    return [e for e, _ in events]


def fake_llm(calls, cloud_tokens=None, cloud_error=None, checker_error=None, verdict="SUPPORTED: matches"):
    async def fake(where, model, system, prompt, **kw):
        calls.append({"where": where, "model": model, "system": system, "prompt": prompt, **kw})
        if where == "cloud":
            assert kw.get("approved") is True
            if cloud_error:
                raise cloud_error
            for t in cloud_tokens or ["Report [S1]."]:
                yield t
            return
        if system == agents.ANALYST_SYSTEM:
            for t in ["- Panels convert sunlight [S1]. ", "- About twenty percent efficient [S1]."]:
                yield t
        elif system == agents.WRITER_SYSTEM:
            for t in ["## Summary\n", "Panels convert sunlight into power [S1]. ", "Made-up claim [S9] [3]."]:
                yield t
        elif system == agents.CHECK_SYSTEM:
            if checker_error:
                raise checker_error
            yield verdict
        else:  # redact.find_names
            yield "[]"
    return fake


@pytest.fixture
def patch_llm(monkeypatch):
    def _patch(**kw):
        calls = []
        f = fake_llm(calls, **kw)
        monkeypatch.setattr(agents, "stream_llm", f)
        monkeypatch.setattr(redact, "stream_llm", f)
        return calls
    return _patch


def test_local_pipeline_end_to_end(patch_llm):
    calls = patch_llm()
    sess = session()
    ev = asyncio.run(collect(run_research(session=sess, topic="solar panels", urls=[], documents=[DOC])))
    n = names(ev)
    assert n[-1] == "done" and "error" not in n
    assert n.index("stage") < n.index("route") < n.index("source") < n.index("claim_check")
    assert not any(c["where"] == "cloud" for c in calls)
    checks = [d for e, d in ev if e == "claim_check"]
    assert [c["verdict"] for c in checks] == ["supported"]  # invented [S9] and [3] were removed
    assert "replace" in n  # the UI is told to swap in the cleaned text
    stats = dict(ev)["stats"]
    assert stats["local_pct"] == 100.0 and stats["bytes_cloud"] == 0
    assert stats["claims_verified"] == 1 and stats["claims_flagged"] == 0
    rid = dict(ev)["saved"]["report_id"]
    saved = storage.get_report(sess.user_id, sess.key, rid)
    assert "Panels convert" in saved["markdown"] and saved["route"] == "local"
    assert "[S9]" not in saved["markdown"] and "[3]" not in saved["markdown"]
    assert "## Sources" in saved["markdown"] and "[S1] notes.txt (upload:notes.txt)" in saved["markdown"]
    assert "Based on only 1 source." in saved["markdown"]  # coverage note added by code
    assert storage.verify_audit_chain()


def test_tokens_stream_incrementally(patch_llm):
    patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC])))
    writer_tokens = [d["text"] for e, d in ev if e == "token" and d["stage"] == "writer"]
    assert len(writer_tokens) >= 3


def test_sensitive_cloud_needs_approval_and_is_redacted(patch_llm, enable_cloud):
    calls = patch_llm(cloud_tokens=["Contact ", "[EMA", "IL_1]", " about panels [S1]."])
    sess, broker = session(), ApprovalBroker()
    seen = {}

    def on_event(item):
        ev, data = item
        if ev == "approval_required":
            seen.update(data)
            assert broker.resolve(data["id"], sess.user_id, True)

    ev = asyncio.run(collect(run_research(
        session=sess, topic="Report for ali@example.com on solar", urls=[], documents=[DOC],
        opt_in_cloud=True, broker=broker), on_event))
    assert "ali@example.com" not in seen["payload"] and "[EMAIL_1]" in seen["payload"]
    cloud_calls = [c for c in calls if c["where"] == "cloud"]
    assert len(cloud_calls) == 1 and "ali@example.com" not in cloud_calls[0]["prompt"]
    # raw document text never goes to the cloud
    assert "photovoltaic" not in cloud_calls[0]["prompt"]
    report = "".join(d["text"] for e, d in ev if e == "token" and d["stage"] == "writer")
    assert "Contact ali@example.com about panels [S1]." in report and "[EMAIL_1]" not in report
    assert dict(ev)["stats"]["bytes_cloud"] > 0 and names(ev)[-1] == "done"


def test_denied_approval_falls_back_to_local(patch_llm, enable_cloud):
    calls = patch_llm()
    sess, broker = session(), ApprovalBroker()
    on = lambda item: item[0] == "approval_required" and broker.resolve(item[1]["id"], sess.user_id, False)
    ev = asyncio.run(collect(run_research(session=sess, topic="solar", urls=[], documents=[DOC],
                                          opt_in_cloud=True, broker=broker), on))
    assert not any(c["where"] == "cloud" for c in calls)
    assert any(e == "warning" and d["code"] == "cloud_denied" for e, d in ev)
    assert dict(ev)["stats"]["bytes_cloud"] == 0 and names(ev)[-1] == "done"


def test_approval_timeout_means_no(patch_llm, enable_cloud):
    calls = patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC],
                                          opt_in_cloud=True, broker=ApprovalBroker(),
                                          approval_timeout=0.05)))
    assert not any(c["where"] == "cloud" for c in calls) and names(ev)[-1] == "done"


def test_cannot_approve_someone_elses_request():
    b = ApprovalBroker()

    async def go():
        rid, fut = b.create("alice")
        assert not b.resolve(rid, "mallory", True)
        assert b.resolve(rid, "alice", True) and await fut is True
    asyncio.run(go())


def test_cloud_failure_falls_back_to_local_with_reset(patch_llm, enable_cloud):
    patch_llm(cloud_error=CloudUnavailable())
    sess, broker = session(), ApprovalBroker()
    on = lambda item: item[0] == "approval_required" and broker.resolve(item[1]["id"], sess.user_id, True)
    ev = asyncio.run(collect(run_research(session=sess, topic="solar", urls=[], documents=[DOC],
                                          opt_in_cloud=True, broker=broker), on))
    assert "reset" in names(ev) and names(ev)[-1] == "done"
    assert any(e == "warning" and d["code"] == "cloud_unavailable" for e, d in ev)


def test_cloud_not_configured_stays_local(patch_llm):
    calls = patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC],
                                          opt_in_cloud=True)))
    assert not any(c["where"] == "cloud" for c in calls)
    assert any(e == "warning" and d["code"] == "cloud_not_configured" for e, d in ev)


def test_offline_never_uses_cloud(patch_llm, enable_cloud):
    calls = patch_llm()
    asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC],
                                     offline=True, allow_cloud=True, opt_in_cloud=True)))
    assert not any(c["where"] == "cloud" for c in calls)


def test_no_sources_is_a_clear_error(patch_llm):
    patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[])))
    assert names(ev)[-1] == "error" and ev[-1][1]["code"] == "source_fetch_failed"


def test_one_bad_url_does_not_kill_the_run(patch_llm):
    patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar",
                                          urls=["http://127.0.0.1/admin"], documents=[DOC])))
    assert any(e == "warning" and d["code"] == "unsafe_url" for e, d in ev)
    assert names(ev)[-1] == "done"


def test_missing_checker_model_degrades_gracefully(patch_llm):
    patch_llm(checker_error=ModelNotFound("gemma3:1b"))
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC])))
    verdicts = [d["verdict"] for e, d in ev if e == "claim_check"]
    assert verdicts == ["unverified"] and names(ev)[-1] == "done"
    assert sum(1 for e, d in ev if e == "warning" and d["code"] == "model_not_found") == 1


def test_health_topics_get_disclaimer(patch_llm):
    patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="patient diagnosis trends",
                                          urls=[], documents=[DOC])))
    text = "".join(d["text"] for e, d in ev if e == "token" and d["stage"] == "writer")
    assert "Not medical advice" in text


def test_claim_parsing_and_verdicts():
    claims = split_claims("# Title\n- One important fact here [S1]. Two more important facts [S2][S3].\n"
                          "No cite here.\n> note [S4]\nOne important fact here [S1].")  # repeat skipped
    assert claims == [("One important fact here [S1].", [1]),
                      ("Two more important facts [S2][S3].", [2, 3])]
    assert parse_verdict("UNSUPPORTED: no") == "unsupported"
    assert parse_verdict("Supported: yes") == "supported"
    assert parse_verdict("maybe") == "unverified"


def test_tool_activity_is_logged_and_contains_no_content(patch_llm):
    patch_llm()
    sess = session()
    ev = asyncio.run(collect(run_research(session=sess, topic="solar panels", urls=[], documents=[DOC])))
    tools = [d for e, d in ev if e == "tool"]
    got = [t["name"] for t in tools]
    assert got[0] == "route_task" and "load_document" in got and "analyze_sources" in got
    assert "write_report" in got and got.count("check_claims") == 1 and got[-1] == "save_report"
    blob = json.dumps(tools)
    assert "photovoltaic" not in blob and "Solar panels convert" not in blob
    saved = storage.get_report(sess.user_id, sess.key, dict(ev)["saved"]["report_id"])
    assert [t["name"] for t in saved["tools"]][:2] == ["route_task", "load_document"]
    assert saved["approval"] is None and len(saved["sources"][0]["sha256"]) == 64


def test_tool_log_never_contains_redacted_values(patch_llm, enable_cloud):
    patch_llm(cloud_tokens=["Done [1]."])
    sess, broker = session(), ApprovalBroker()
    on = lambda item: item[0] == "approval_required" and broker.resolve(item[1]["id"], sess.user_id, True)
    ev = asyncio.run(collect(run_research(session=sess, topic="Report for ali@example.com", urls=[],
                                          documents=[DOC], opt_in_cloud=True, broker=broker), on))
    names_ = [d["name"] for e, d in ev if e == "tool"]
    assert "redact" in names_ and "request_approval" in names_
    assert "ali@example.com" not in json.dumps([d for e, d in ev if e == "tool"])
    saved = storage.get_report(sess.user_id, sess.key, dict(ev)["saved"]["report_id"])
    assert saved["approval"] is True


def test_failed_url_is_logged_as_error_tool(patch_llm):
    patch_llm()
    ev = asyncio.run(collect(run_research(session=session(), topic="solar",
                                          urls=["http://127.0.0.1/admin"], documents=[DOC])))
    bad = [d for e, d in ev if e == "tool" and d["name"] == "collect_url"]
    assert bad and bad[0]["status"] == "error" and "unsafe_url" in bad[0]["detail"]


def test_clean_citations_removes_invented_ids_and_bare_numbers():
    from app.agents import clean_citations
    out = clean_citations("Fact one [S1]. Invented [S5]. Numbered [3] bullet .", {1})
    assert out == "Fact one [S1]. Invented. Numbered bullet."


def test_model_that_numbers_bullets_does_not_break_the_report(monkeypatch):
    """Regression: a small model used [1]..[5] as bullet numbers with only one source."""
    async def fake(where, model, system, prompt, **kw):
        if system == agents.ANALYST_SYSTEM:
            yield "- [1] Fact A [S1].\n- [2] Fact B [S1]."
        elif system == agents.WRITER_SYSTEM:
            yield ("## Summary\nSolar panels convert sunlight [S1]. Solar panels convert sunlight [S1].\n"
                   "## Key findings\n- Another fact about solar panels [2]. Invented claim about batteries [S4].")
        elif system == agents.CHECK_SYSTEM:
            yield "SUPPORTED: ok"
        else:
            yield "[]"
    monkeypatch.setattr(agents, "stream_llm", fake)
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC])))
    checks = [d for e, d in ev if e == "claim_check"]
    texts = [c["claim"] for c in checks]
    assert texts and len(texts) == len(set(texts))               # no duplicates
    assert not any("[S4]" in t or "[2]" in t for t in texts)     # invented citations are gone
    assert checks[0]["verdict"] == "supported"
    assert names(ev)[-1] == "done"


def test_warns_when_model_cites_nothing(monkeypatch):
    async def fake(where, model, system, prompt, **kw):
        yield "Plain text with no citations at all." if system == agents.WRITER_SYSTEM else "- fact [S1]."
    monkeypatch.setattr(agents, "stream_llm", fake)
    ev = asyncio.run(collect(run_research(session=session(), topic="solar", urls=[], documents=[DOC])))
    assert any(e == "warning" and d["code"] == "no_citations" for e, d in ev)
    assert names(ev)[-1] == "done"


def test_dedupe_lines_keeps_headings_and_first_copy():
    from app.agents import dedupe_lines
    text = "## Key findings\n- Fact A [S1].\n- Fact A [S1].\n\n## Limitations\n- Fact B [S1]."
    assert dedupe_lines(text) == "## Key findings\n- Fact A [S1].\n\n## Limitations\n- Fact B [S1]."


def _src():
    from app.collector import Source
    return [Source(1, "IterSCI page", "https://example.org/a", [
        "IterSCI is an Auto Research System designed for AI4S that automates the research loop "
        "from literature review to analysis and reporting.",
        "The platform is built for research teams with permissions and asset management."])]


def test_attribute_citations_cites_strong_matches_only():
    from app.agents import attribute_citations
    text = ("## Summary\n"
            "IterSCI is an automated research system designed for AI4S research loops.\n"
            "Bananas are yellow fruit that grow in tropical climates around the world.\n"
            "## Limitations\nThe platform is built for research teams with permissions here.")
    out = attribute_citations(text, _src())
    assert "research loops [S1]." in out                    # strong match gets a citation
    assert "around the world." in out and "world [S" not in out  # unrelated stays uncited
    assert out.splitlines()[-1] == "The platform is built for research teams with permissions here."


def test_find_uncited_skips_limitations_and_short_text():
    from app.agents import find_uncited
    text = ("## Summary\nBananas are yellow fruit that grow in tropical climates around the world.\n"
            "Short one.\n## Limitations\nThis long sentence should be ignored because it is in limitations.")
    assert find_uncited(text) == ["Bananas are yellow fruit that grow in tropical climates around the world."]


def test_near_duplicate_lines_are_dropped():
    from app.agents import dedupe_lines
    a = "Key Fact 3: The system is designed for AI4S which means it is tuned for research in many fields."
    b = "Key Fact 5: The system is designed for AI4S which means it is tuned for research in many fields."
    assert dedupe_lines(a + "\n" + b).count("Key Fact") == 1


def test_model_that_never_cites_still_gets_a_verified_report(monkeypatch):
    """Regression for the real run: qwen 1.5B wrote the report with no [S1] at all."""
    async def fake(where, model, system, prompt, **kw):
        if system == agents.ANALYST_SYSTEM:
            yield "IterSCI automates the research loop."
        elif system == agents.WRITER_SYSTEM:
            yield ("## Summary\nIterSCI is an Auto Research System designed for AI4S that automates the "
                   "research loop.\n## Key findings\n- Bananas are yellow fruit that grow in tropical "
                   "climates around the world.\n## Limitations\nOnly one source was used here today.")
        elif system == agents.CHECK_SYSTEM:
            yield "SUPPORTED: matches"
        else:
            yield "[]"
    monkeypatch.setattr(agents, "stream_llm", fake)
    doc = Upload("page.txt", "IterSCI is an Auto Research System designed for AI4S that automates the "
                             "research loop from literature review to analysis and reporting.")
    ev = asyncio.run(collect(run_research(session=session(), topic="agents", urls=[], documents=[doc])))
    checks = [d for e, d in ev if e == "claim_check"]
    assert [c["verdict"] for c in checks] == ["supported", "unverified"]
    assert checks[0]["cites"] == [1] and checks[1]["reason"] == "no matching passage in the sources"
    assert dict(ev)["stats"]["claims_verified"] == 1 and dict(ev)["stats"]["claims_flagged"] == 1
    assert "replace" in names(ev) and names(ev)[-1] == "done"


def test_orphan_citation_moves_back_into_its_sentence():
    from app.agents import clean_citations
    assert clean_citations("Loop automated. [S1] Next fact here.", {1}) == "Loop automated [S1]. Next fact here."


def test_claim_list_has_no_fragments_markdown_or_near_duplicates():
    text = ("## Summary\nIterSCI automates the entire research loop from exploration to results [S1].\n"
            "## Key findings\n- **Automated Research Loop**: IterSCI automates the entire research loop "
            "from exploration to results [S1].\n- [S1]\n- It produces reusable artifacts for every step [S1].")
    claims = split_claims(text)
    assert [c[0] for c in claims] == [
        "IterSCI automates the entire research loop from exploration to results [S1].",
        "It produces reusable artifacts for every step [S1]."]
    assert all("*" not in c[0] for c in claims)