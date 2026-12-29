from tests.test_knowledge import RELATED, resolve
from tests.test_security import ActionAnalyzer
from tests.test_workflow import FakeAnalyzer, client_factory, post  # noqa: F401


def decide(client, incident_id, action, decision, status=200):
    resp = client.post(
        f"/api/v1/incidents/{incident_id}/actions/{action['action_id']}/decision",
        json={"decision": decision, "reviewer": "sam", "justification": "Checked by hand."},
    )
    assert resp.status_code == status, resp.text
    return resp.json()


def queue(client, approval="required"):
    return client.get("/api/v1/actions", params={"approval": approval}).json()


def test_action_moves_from_queue_to_approved_to_executed(client_factory):  # noqa: F811
    client = client_factory(ActionAnalyzer())
    incident_id = post(client).json()["id"]

    [waiting] = queue(client)  # the prohibited action is never queued
    action = waiting["action"]
    assert waiting["incident_id"] == incident_id and action["command"] is None

    decide(client, incident_id, action, "executed", status=409)  # must be approved first
    decide(client, incident_id, action, "approve")
    assert queue(client) == []
    [approved] = queue(client, "approved")
    assert approved["action"]["command"] == "reboot"

    done = decide(client, incident_id, action, "executed")
    assert done["report"]["recommended_actions"][0]["approval"] == "executed"
    assert queue(client, "approved") == []
    decide(client, incident_id, action, "reject", status=409)  # it can't be undone
    events = [e["event"] for e in done["audit_events"]]
    assert events[-2:] == ["action_approve", "action_executed"]


def test_resolved_incidents_leave_the_queue_and_are_locked(client_factory):  # noqa: F811
    client = client_factory(ActionAnalyzer())
    incident_id = post(client).json()["id"]
    [waiting] = queue(client)
    resolve(client, incident_id)
    assert queue(client) == []
    decide(client, incident_id, waiting["action"], "approve", status=409)


def test_incident_list_filters(client_factory):  # noqa: F811
    client = client_factory(FakeAnalyzer("ok", "fail"))
    good = post(client, service="checkout-api").json()["id"]
    bad = post(client, logs=RELATED, service="billing").json()["id"]
    resolve(client, good)

    def ids(**params):
        resp = client.get("/api/v1/incidents", params=params)
        assert resp.status_code == 200
        return [i["id"] for i in resp.json()]

    assert ids() == [bad, good]
    assert ids(limit=1, offset=1) == [good]
    assert ids(status="failed") == ids(service="billing") == ids(resolved=False) == [bad]
    assert ids(severity="high") == ids(resolved=True) == [good]
    assert client.get("/api/v1/incidents", params={"limit": 0}).status_code == 422


def test_recurring_incident_returns_to_the_top(client_factory):  # noqa: F811
    client = client_factory(FakeAnalyzer())
    first = post(client).json()["id"]
    post(client, logs=RELATED)
    post(client)
    assert client.get("/api/v1/incidents").json()[0]["id"] == first
