"""engine/agents/loop/past_claims.py (SG-6): the claims an earlier answer makes, in Italian and English, and the ones it
retracts."""

from __future__ import annotations

from engine.agents.loop.past_claims import extract, of_messages, same_target


def _claims(text):
    return {(claim.kind, claim.type, claim.target, claim.value) for claim in extract(text, "m1").claims}


def test_italian_claims_of_every_kind():
    assert _claims("Ho riavviato il servizio nginx, ora è attivo.") == {("running", "service", "nginx", "")}
    assert _claims("postgresql.service è stato riavviato correttamente.") == {("running", "service", "postgresql", "")}
    assert _claims("Il file report.csv è pronto.") == {("exists", "path", "report.csv", "")}
    assert _claims("Ho eliminato /tmp/old.log.") == {("deleted", "path", "/tmp/old.log", "")}
    assert _claims("Ho fatto il push su origin/main.") == {("pushed", "branch", "main", "")}
    assert _claims("Ho inviato l'email a mario.rossi@example.com.") == {
        ("sent", "address", "mario.rossi@example.com", "")}
    assert _claims("Il server è attivo su http://localhost:8000/app.") == {
        ("running", "url", "localhost:8000/app", "")}
    assert ("count", "path", "/home/u/report.pdf", "120") in _claims("Ho creato /home/u/report.pdf con 120 righe.")


def test_english_claims_of_every_kind():
    assert _claims("I restarted the nginx service and it is running again.") == {("running", "service", "nginx", "")}
    assert _claims("The commit a1b2c3d is committed.") == {("committed", "sha", "a1b2c3d", "")}
    assert _claims("I saved notes/todo.md for you.") == {("exists", "path", "notes/todo.md", "")}
    assert _claims("The file src/app.py has 80 lines.") == {("count", "path", "src/app.py", "80")}
    assert _claims("I stopped the docker service.") == {("stopped", "service", "docker", "")}


def test_questions_offers_denials_and_estimates_claim_nothing():
    for text in ("Vuoi che riavvii nginx?", "If you want, I can restart nginx.", "I'll restart nginx now.",
                 "nginx non è attivo.", "nginx is not running.", "Ho riavviato il computer.",
                 "Il file app.py ha circa 80 righe.", "```\nsystemctl restart nginx  # restarted\n```"):
        assert not [claim for claim in extract(text).claims if claim.kind != "exists"], text


def test_a_denial_or_a_correction_retracts_the_target():
    assert ("service", "nginx") in extract("nginx non è attivo.").retracted
    corrected = extract("Ti devo una correzione: prima ho scritto \"Ho riavviato nginx.\", ma risulta inattivo.")
    assert not corrected.claims and ("service", "nginx") in corrected.retracted


def _message(mid, role, content):
    return {"id": mid, "role": role, "content": content}


def test_the_chat_keeps_the_latest_answer_about_a_target_and_drops_retracted_ones():
    messages = [_message("u1", "user", "riavvia nginx"), _message("a1", "assistant", "Ho riavviato nginx."),
                _message("u2", "user", "e redis?"), _message("a2", "assistant", "Ho riavviato il servizio redis."),
                _message("u3", "user", "ok"), _message("a3", "assistant", "Mi correggo: redis risulta inattivo."),
                _message("u4", "user", "controlla nginx"),
                _message("a4", "assistant", "Ho riavviato docker.")]   # after the last user message: this turn's
    claims = of_messages(messages)
    assert [(claim.target, claim.turn_id) for claim in claims] == [("nginx", "a1")]


def test_targets_match_by_name_prefix_and_page():
    assert same_target("path", "report.pdf", "/home/u/workspace/report.pdf")
    assert not same_target("path", "report.pdf", "/home/u/old_report.pdf")
    assert same_target("sha", "a1b2c3d", "a1b2c3d4e5f6")
    assert same_target("url", "localhost:8000/app", "localhost:8000")
    assert not same_target("service", "nginx", "nginx-proxy")
