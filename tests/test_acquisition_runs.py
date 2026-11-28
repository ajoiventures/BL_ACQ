from fastapi.testclient import TestClient
from test_api import app,F,A,O,conn
import uuid
import pytest
from backend.core import acquisition_runs
client=TestClient(app)

def start(backend='cpu_reference',size=1000,key=None):
    return client.post('/api/acquisition-runs',headers=F,json={'request_id':key or str(uuid.uuid4()),'backend':backend,'batch_size':size})
def step(r,action='advance',headers=F):
    return client.post('/api/acquisition-runs/'+r['id']+'/step',headers=headers,json={'version':r['version'],'action':action})
def test_pipeline_replay_pause_resume_and_complete():
    key=str(uuid.uuid4());r=start(key=key).json();assert r['total']==6965
    assert start(key=key).json()['id']==r['id'];assert start(size=500,key=key).status_code==409
    prior=r;r=step(r).json();assert r['cursor']==1000 and r['actual_backend']=='cpu_reference'
    assert step(prior).status_code==409
    r=step(r,'pause').json();assert r['state']=='PAUSED' and step(r).status_code==409
    assert step(r,'resume',A).status_code==403
    r=TestClient(app).get('/api/acquisition-runs/'+r['id'],headers=F).json();assert r['cursor']==1000
    r=step(r,'resume').json()
    while r['state']!='COMPLETED':r=step(r).json()
    assert r['cursor']==6965 and len(r['batches'])==7 and sum(b['counts']['unknown'] for b in r['batches'])==6965
    assert r['offer_ready']==0 and step(r).status_code==409
    p=client.get('/api/acquisition-runs/'+r['id']+'/properties?limit=25',headers=F).json()
    assert p['matches']==6965 and len(p['items'])==25 and all(x['run_result']['screen']=='HOLD' for x in p['items'])
    q=p['items'][0]['parcel_key'];p2=client.get('/api/acquisition-runs/'+r['id']+'/properties',params={'q':q},headers=F).json();assert p2['matches']==1
    evidence_path = '/api/acquisition-runs/' + r['id'] + '/evidence/' + q
    evidence = client.get(evidence_path, headers=F).raise_for_status().json()
    assert evidence['decision_gates'] == dict.fromkeys(('buyable', 'fundable', 'sellable'), 'UNKNOWN')
    assert evidence['next_action'] and client.get(evidence_path, headers=O).status_code == 403
    with conn() as db:assert db.execute('SELECT count(*) FROM acq_results WHERE run_id=?',(r['id'],)).fetchone()[0]==6965

def test_permissions_and_cancel():
    assert client.get('/api/acquisition-runs',headers=O).status_code==403
    assert client.post('/api/acquisition-runs',headers=A,json={'request_id':'denied'}).status_code==403
    r=start().json();r=step(r,'cancel').json();assert r['state']=='CANCELLED' and step(r).status_code==409

def test_cuda_unavailable_does_not_fallback(monkeypatch):
    from backend.core.acquisition_batch import BackendUnavailable
    def fail(*a,**kw):raise BackendUnavailable('Test GPU unavailable')
    monkeypatch.setattr(acquisition_runs,'screen',fail)
    r=start('cuda').json();r=step(r).json();assert r['state']=='FAILED' and r['actual_backend'] is None and r['cursor']==0 and not r['batches']
    r=step(r,'resume').json();assert r['state']=='READY' and r['backend']=='cuda'

def test_orange_roll_requires_explicit_quarantine_and_preserves_unknown_lawful_units(monkeypatch):
    key = str(uuid.uuid4())
    request = {"request_id":key, "backend":"cpu_reference", "batch_size":10000,
               "snapshot_source":"orange_2026_final_roll"}
    monkeypatch.delenv("BR_ENABLE_ORANGE_RESEARCH_SNAPSHOT", raising=False)
    assert client.post("/api/acquisition-runs", headers=F, json=request).status_code == 409
    monkeypatch.setenv("BR_ENABLE_ORANGE_RESEARCH_SNAPSHOT", "1")
    created = client.post("/api/acquisition-runs", headers=F, json=request).json()
    assert created["total"] == 6078
    assert client.post("/api/acquisition-runs", headers=F, json=request).json()["id"] == created["id"]
    assert client.post("/api/acquisition-runs", headers=F, json={
        **request, "snapshot_source":"retained",
    }).status_code == 409
    done = step(created).json()
    assert done["state"] == "COMPLETED" and done["offer_ready"] == 0
    counts = done["batches"][0]["counts"]
    assert (counts["reported_2"],counts["reported_3"],counts["reported_4"]) == (5143,462,473)
    assert counts["unknown"] == 6078 and counts["eligible"] == 0
    path = f"/api/acquisition-runs/{done['id']}"
    verification_path = path + "/batches/0/verification"
    replay = client.get(verification_path, headers=A)
    assert replay.status_code == 200 and replay.headers["Cache-Control"] == "private, no-store"
    verified = replay.json()
    assert verified["records_verified"] == 6078
    assert verified["input_sha256"] == done["batches"][0]["input_sha256"]
    assert verified["results_sha256"] == done["batches"][0]["results_sha256"]
    assert client.get(verification_path, headers=O).status_code == 403
    assert client.get(path + "/batches/1/verification", headers=A).status_code == 404
    page = client.get(path + "/properties", headers=F).json()
    assert page["manifest"]["source_gate"]["disposition"] == "HOLD"
    assert page["items"][0]["run_result"]["legal_units"] is None
    assert page["manifest"]["source_context"]["sale_observations"] == 917
    assert page["manifest"]["source_context"]["parcels_with_county_points"] == 296
    source_context = page["manifest"]["source_context"]
    assert source_context["contract"] == "br-orange-roll-context/2"
    for name, source_key in (("sales", "FDOR"), ("point", "COUNTY_GIS")):
        gate = source_context[name]["source_gate"]
        assert gate["source_key"] == source_key and gate["disposition"] == "HOLD"
        assert not any(gate[field] for field in (
            "data_release_authorized", "outreach_authorized", "training_authorized",
        ))
    evidence_path = path + "/evidence/12095:282201584400060"
    evidence = client.get(evidence_path, headers=F).json()
    context = evidence["source_context"]
    assert any(s["clerk_reference"] == "20250693076" and s["reported_consideration_dollars"] == 400000
               for s in context["recorded_sales"])
    assert context["county_internal_point"]["county_feature_id"] == 344286
    assert evidence["geometry"] is evidence["financial_inputs"] is evidence["legal_units"] is None

    cohort = client.post("/api/acquisition-cohorts", headers=F, json={"run_id":done["id"]}).json()
    assert cohort["total"] == 6078
    assert client.get(f"/api/acquisition-cohorts/{cohort['id']}/qgis.csv", headers=F).status_code == 409
    monkeypatch.delenv("BR_ENABLE_ORANGE_RESEARCH_SNAPSHOT")
    assert client.get(path, headers=F).status_code == 404
    assert client.get(verification_path, headers=A).status_code == 404
    assert client.get(f"/api/acquisition-cohorts/{cohort['id']}", headers=F).status_code == 404
    assert all(item["id"] != done["id"] for item in client.get("/api/acquisition-runs", headers=F).json())

def test_worker_lease_budget_retry_expiry_and_operator_pause(monkeypatch):
    from types import SimpleNamespace
    from backend.core import acquisition_leases

    clock = [1000.0]
    monkeypatch.setattr(acquisition_leases, "time", SimpleNamespace(time=lambda: clock[0]))
    run = start().json()
    path = f"/api/acquisition-runs/{run['id']}"
    one, two, three = (str(uuid.uuid4()) for _ in range(3))

    def claim(key, count=1, seconds=10):
        return client.post(path + "/worker-lease", headers=F,
                           json={"lease_id":key, "seconds":seconds, "batches":count})

    def advance(record, key):
        return client.post(path + "/step", headers=F, json={
            "version":record["version"], "action":"advance", "lease_id":key,
        })

    assert claim(one).json()["replay"] is False
    assert claim(one, seconds=8).status_code == 409
    assert claim(two).status_code == 409
    assert step(run).status_code == 409
    committed = advance(run, one).json()
    assert committed["cursor"] == 1000
    assert claim(one).json()["remaining"] == 0
    assert advance(committed, one).status_code == 409
    clock[0] += 11
    assert claim(one).status_code == 409
    assert claim(two).json()["remaining"] == 1
    assert advance(committed, one).status_code == 409
    paused = step(committed, "pause").json()
    assert paused["state"] == "PAUSED"
    assert advance(paused, two).status_code == 409
    resumed = step(paused, "resume").json()
    assert claim(three).status_code == 200
    assert client.delete(path + "/worker-lease/" + three, headers=F).json()["released"] is True
    assert step(resumed).json()["cursor"] == 2000

def test_worker_credential_has_one_run_and_no_operator_authority(monkeypatch):
    run = start().json()
    other = start().json()
    path = f"/api/acquisition-runs/{run['id']}"
    token = uuid.uuid4().hex
    worker = {"Authorization": f"Bearer {token}"}
    monkeypatch.setenv("BR_ACQ_WORKER_TOKEN", token)
    assert client.get(path, headers=worker).status_code == 403
    monkeypatch.setenv("BR_ACQ_WORKER_RUN_ID", run["id"])
    denied_gets = (
        "/api/acquisition-runs", f"/api/acquisition-runs/{other['id']}", path + "/properties",
        "/api/tickets", "/api/bootstrap",
    )
    assert all(client.get(p, headers=worker).status_code == 403 for p in denied_gets)
    assert client.post("/api/acquisition-runs", headers=worker,
                       json={"request_id":uuid.uuid4().hex}).status_code == 403
    state = client.get(path, headers=worker).json()
    assert state["cursor"] == 0 and "snapshot_id" not in state and "batches" not in state
    for action in ("pause", "resume", "cancel", "advance"):
        assert client.post(path + "/step", headers=worker,
                           json={"version":state["version"], "action":action}).status_code == 403
    lease = str(uuid.uuid4())
    assert client.post(path + "/worker-lease", headers=worker,
                       json={"lease_id":lease,"seconds":30,"batches":1}).status_code == 200
    for expiry in ("invalid", "2099-01-01T00:00:00", "2000-01-01T00:00:00Z"):
        monkeypatch.setenv("BR_ACQ_WORKER_EXPIRES_AT", expiry)
        assert client.get(path, headers=worker).status_code == 403
        assert client.post(path + "/step", headers=worker, json={
            "version": state["version"], "action": "advance", "lease_id": lease,
        }).status_code == 403
        assert client.get(path, headers=F).json()["cursor"] == 0
    monkeypatch.setenv("BR_ACQ_WORKER_EXPIRES_AT", "2099-01-01T00:00:00+00:00")
    updated = client.post(path + "/step", headers=worker, json={
        "version":state["version"], "action":"advance", "lease_id":lease,
    }).json()
    assert updated["cursor"] == 1000 and "snapshot_id" not in updated
    with conn() as db:
        assert db.execute("SELECT actor FROM audit WHERE object_id=? AND action='ACQ_RUN_STEP'",
                          (run["id"],)).fetchone()[0] == "ACQ_WORKER"
    monkeypatch.setenv("BR_ACQ_WORKER_TOKEN", uuid.uuid4().hex)
    assert client.get(path, headers=worker).status_code == 401
    monkeypatch.setenv("BR_ACQ_WORKER_TOKEN", F["Authorization"].removeprefix("Bearer "))
    assert client.get(path, headers=F).status_code == 403

def test_college_park_viewport_scope_revision_and_selection():
    from backend.core.college_park_viewport import REVISION, SELECTION
    from shapely.geometry import shape
    import json

    path = "/api/acquisition-map/college-park"
    params = dict(west=-81.45, south=28.50, east=-81.30, north=28.65, zoom=16)
    assert client.get(path, params=params).status_code == 401
    assert client.get(path, params=params, headers=O).status_code == 403
    response = client.get(path, params=params, headers=A)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    expected = json.loads(SELECTION.read_bytes())["features"]
    assert response.json()["features"] == expected
    assert response.json()["revision"] == REVISION
    assert response.json()["data_release_authorized"] is False
    first = expected[0]
    x, y = shape(first["geometry"]).representative_point().coords[0]
    small = dict(west=x-.000001, south=y-.000001, east=x+.000001, north=y+.000001, zoom=16)
    subset = client.get(path, params=small, headers=F).json()
    assert [f["id"] for f in subset["features"]] == [first["id"]]
    assert client.get(path, params={**params, "zoom": 14}, headers=F).json()["features"] == []
    assert client.get(path, params={**params, "revision": "old"}, headers=F).status_code == 409
    assert client.get(path, params={**params, "west": -83}, headers=F).status_code == 422


def test_batch_verification_rejects_altered_and_missing_results():
    import json
    import sqlite3

    import pytest

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    acquisition_runs.initialize(db)
    parcel = {"parcel_key": "12095:000000000000001", "reported_units": 2}
    db.execute("INSERT INTO acq_snapshots VALUES(?,?,?)", ("snapshot", "{}", 1))
    db.execute("INSERT INTO acq_parcels VALUES(?,?,?,?)",
               ("snapshot", 0, parcel["parcel_key"], json.dumps(parcel)))
    db.execute("INSERT INTO acq_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               ("run", "request", "snapshot", "cpu_reference", 1, "READY", 0, 1, 1, None,
                acquisition_runs.now()))
    acquisition_runs.step(db, "run", 1, "advance")
    assert acquisition_runs.verify_batch(db, "run", 0)["records_verified"] == 1

    # Simulate corruption outside the application in this disposable database.
    db.execute("DROP TRIGGER acq_results_no_update")
    db.execute("UPDATE acq_results SET result=json_set(result, '$.screen', 'ALTERED')")
    with pytest.raises(ValueError, match="digest mismatch"):
        acquisition_runs.verify_batch(db, "run", 0)
    db.execute("DROP TRIGGER acq_results_no_delete")
    db.execute("DELETE FROM acq_results")
    with pytest.raises(ValueError, match="incomplete"):
        acquisition_runs.verify_batch(db, "run", 0)
    db.close()


def test_preparation_packet_binds_worker_task_and_retry():
    run = start().json()
    base = f'/api/acquisition-runs/{run["id"]}'
    assert client.get(base + "/preparation-context", headers=O).status_code == 403
    packet = client.get(base + "/preparation-context", headers=A).json()
    assert packet["queue_available"] and packet["source_manifest_sha256"]
    assert packet["worker_scope"]["requested_backend"] == "cpu_reference"
    assert packet["worker_scope"]["output_contract"] == "PERSISTED_ACQUISITION_BATCH_RECEIPT"
    assert not packet["worker_scope"]["external_authority"]
    body = {"task_id": str(uuid.uuid4()), "batches": 1,
            "expected_version": packet["expected_version"], "context_sha256": "0" * 64}
    assert client.post(base + "/worker-task", headers=F, json=body).status_code == 409
    assert client.get(base + "/worker-task", headers=A).json()["task"] is None
    body["context_sha256"] = packet["context_sha256"]
    queued = client.post(base + "/worker-task", headers=F, json=body).json()
    assert queued["context_sha256"] == packet["context_sha256"] and not queued["replay"]
    assert client.post(base + "/worker-task", headers=F, json=body).json()["replay"]
    assert client.post(base + "/worker-task", headers=F, json={**body, "context_sha256": "0" * 64}).status_code == 409
    assert not client.get(base + "/preparation-context", headers=A).json()["queue_available"]


def test_parcel_preparation_packet_rejects_changed_evidence():
    from datetime import date, timedelta

    run = start().json()
    base = f'/api/acquisition-runs/{run["id"]}'
    parcel = client.get(base + "/properties", headers=F).json()["items"][2]["parcel_key"]

    def preview():
        response = client.get(base + "/preparation-context", params={"parcel_key": parcel}, headers=A)
        assert response.status_code == 200
        return response.json()

    original = preview()
    metric = "lot_coverage_ratio"
    today = date.today()
    claim = {
        "run_id": run["id"], "parcel_key": parcel, "metric": metric, "value": "0.41",
        "source_ref": "fixture://preparation/lot", "excerpt": "Synthetic lot coverage observation",
        "source_date": today.isoformat(), "valid_until": (today + timedelta(days=7)).isoformat(),
    }
    proposed = client.post("/api/parcel-metric-evidence", headers=F, json=claim).json()["claim"]
    changed = preview()
    assert changed["expected_version"] == original["expected_version"]
    evidence = changed["parcel_evidence"]
    assert evidence["legal_units"] is None
    assert proposed["id"] in evidence["reviewed_metrics"][metric]["pending_claim_ids"]
    assert changed["context_sha256"] != original["context_sha256"]
    body = {
        "task_id": str(uuid.uuid4()), "batches": 1, "parcel_key": parcel,
        "expected_version": original["expected_version"], "context_sha256": original["context_sha256"],
    }
    assert client.post(base + "/worker-task", headers=F, json=body).status_code == 409
    assert client.get(base + "/worker-task", headers=A).json()["task"] is None
    body["context_sha256"] = changed["context_sha256"]
    queued = client.post(base + "/worker-task", headers=F, json=body)
    assert queued.status_code == 200
    assert queued.json()["context_sha256"] == changed["context_sha256"]


def test_site_discovery_is_bound_to_preparation_and_enqueued_task():
    from datetime import date

    run = step(start(size=10).json()).json()
    base = f'/api/acquisition-runs/{run["id"]}'
    parcels = client.get(base + "/properties", headers=F).json()["items"]
    parcel = parcels[0]["parcel_key"]
    finding = {
        "finding_id": "preparation-site-finding", "topic": "existing_fourplex",
        "state": "OBSERVED", "source_ref": "fixture://site/preparation",
        "source_date": date.today().isoformat(), "summary": "Sample site observation",
    }
    discovery = client.post("/api/investment-paths/from-site", headers=F, json={
        "site_id": parcel, "boundary_revision": "fixture-boundary-1",
        "program_revision": "fixture-program-1", "findings": [finding],
        "run_id": run["id"], "parcel_key": parcel,
    })
    assert discovery.status_code == 200
    retained = discovery.json()["receipt"]
    receipt_id = retained["id"]
    selection = {"run_id": run["id"], "site_receipt_id": receipt_id,
                 "path_id": retained["candidate_paths"][0]["path_id"]}
    cohort_url = "/api/acquisition-cohorts"
    assert client.post(cohort_url, headers=F, json={**selection, "path_id": "no-such-path"}).status_code == 409
    assert client.post(cohort_url, headers=O, json=selection).status_code == 403
    filtered = client.post(cohort_url, headers=F, json=selection)
    assert filtered.status_code == 200
    cohort = filtered.json()
    assert cohort["total"] == 1 and cohort["manifest"]["shortlist"]["program_revision"] == "fixture-program-1"
    assert client.post(cohort_url, headers=F, json=selection).json()["replay"]
    reread = client.get(f'{cohort_url}/{cohort["id"]}', headers=A).json()
    assert [item["parcel_key"] for item in reread["items"]] == [parcel]
    shortlist_run = client.post("/api/acquisition-runs", headers=F, json={
        "request_id": str(uuid.uuid4()), "backend": "cpu_reference",
        "batch_size": 10, "cohort_id": cohort["id"],
    }).json()
    assert shortlist_run["total"] == 1
    assert step(shortlist_run).json()["offer_ready"] == 0
    observed = client.get(f'/api/acquisition-runs/{shortlist_run["id"]}/properties', headers=F).json()
    assert observed["manifest"]["cohort_filters"]["shortlist"]["site_receipt_id"] == receipt_id
    assert [item["parcel_key"] for item in observed["items"]] == [parcel]
    broad = client.post(cohort_url, headers=F, json={"run_id": run["id"]}).json()
    assert broad["total"] == run["total"] and "shortlist" not in broad["manifest"]
    params = {"site_receipt_id": receipt_id, "parcel_key": parcel}
    path = base + "/preparation-context"
    assert client.get(path, headers=A, params={**params, "parcel_key": parcels[1]["parcel_key"]}).status_code == 409
    packet = client.get(path, headers=A, params=params).json()
    assert packet["site_discovery"]["receipt_id"] == receipt_id
    assert packet["site_discovery"]["method_reference_ids"]
    assert packet["site_discovery"]["program_revision"] == "fixture-program-1"
    method = packet["site_discovery"]["method_references"][0]
    assert (method["edition"], method["section"], method["printed_pages"]) == (2, "4.3.1", "86")
    assert len(method["card_sha256"]) == 64 and method["assessment"]["acceptance"]
    assert method["review_depth"] == "EDITION_VERIFIED_CARD_LOCATOR_RETAINED"
    assert method["applicability"] == "SITE_STUDY_METHOD_AND_ASSESSMENT"
    assert "NO_SITE_VERIFICATION" in method["source_quality_flags"]
    assert not method["contradictions_reviewed"]
    assert packet["site_discovery"]["method_application_status"] == "REFERENCE_ONLY_NOT_ASSESSED"
    assert packet["site_discovery"]["findings"][0]["source_ref"] == finding["source_ref"]
    assert packet["site_discovery"]["scope"] == "SOURCE_REPORTED_RESEARCH"
    body = {
        **params, "task_id": str(uuid.uuid4()), "batches": 1,
        "expected_version": packet["expected_version"], "context_sha256": packet["context_sha256"],
    }
    assert client.post(base + "/worker-task", headers=F, json={**body, "site_receipt_id": None}).status_code == 409
    queued = client.post(base + "/worker-task", headers=F, json=body)
    assert queued.status_code == 200
    assert queued.json()["context_sha256"] == packet["context_sha256"]


def test_learning_episode_uses_verified_batch_and_has_no_transaction_outcome():
    run = start(size=10).json()
    url = f'/api/acquisition-runs/{run["id"]}/batches/0/learning-episode'
    assert client.post(url, headers=F).status_code == 404
    assert step(run).status_code == 200
    assert client.post(url, headers=O).status_code == 403
    first = client.post(url, headers=F)
    assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store"
    saved = first.json()
    assert not saved["replay"]
    episode = saved["episode"]
    assert episode["execution_outcome"] == "COMPLETED_VERIFIED"
    assert episode["eligible_records"] == 10
    assert episode["source"]["results_sha256"] == episode["execution_receipt"]["results_sha256"]
    assert episode["acquisition_outcome"] == "UNKNOWN"
    assert episode["realized_cash_cents"] is None and not episode["promotion_authorized"]
    assert client.post(url, headers=F).json() == {**saved, "replay": True}
    read_url = "/api/acquisition-learning-episodes/" + saved["id"]
    assert client.get(read_url, headers=O).status_code == 403
    assert client.get(read_url, headers=A).json()["episode"] == episode


def test_learning_history_retains_failed_attempt_after_retry(monkeypatch):
    def unavailable(*args, **kwargs):
        raise acquisition_runs.BackendUnavailable("Controlled backend unavailable")

    run = start(size=10).json()
    path = f'/api/acquisition-runs/{run["id"]}/learning-attempts'
    assert client.get(path, headers=O).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(acquisition_runs, "screen", unavailable)
        failed = step(run).json()
    assert failed["state"] == "FAILED"
    resumed = step(failed, "resume").json()
    assert step(resumed).status_code == 200

    page = client.get(path, headers=A, params={"limit": 2}).json()
    assert [row["execution_outcome"] for row in page["episodes"]] == ["PENDING", "FAILED"]
    failed_episode = page["episodes"][1]
    assert failed_episode["execution_details"]["error"] == "Controlled backend unavailable"
    assert failed_episode["execution_details"]["requested_backend"] == "cpu_reference"
    assert failed_episode["acquisition_outcome"] == "UNKNOWN"
    assert failed_episode["realized_cash_cents"] is None and not failed_episode["promotion_authorized"]
    later = client.get(path, headers=A, params={"after": page["next_after"]}).json()
    assert [row["run_state"] for row in later["episodes"]] == ["READY", "RUNNING"]
    assert later["next_after"] is None


def test_learning_comparison_freezes_two_cases_and_requires_independent_review(monkeypatch):
    def execute():
        run = start(size=10).json()
        episodes = []
        for offset in (0, 10):
            run = step(run).json()
            endpoint = f'/api/acquisition-runs/{run["id"]}/batches/{offset}/learning-episode'
            episodes.append(client.post(endpoint, headers=F).json()["id"])
        return episodes

    baseline, candidate = execute(), execute()
    pairs = [{"baseline_id": before, "candidate_id": after} for before, after in zip(baseline, candidate)]
    body = {
        "pairs": pairs, "rationale": "Compare two repeat executions on frozen data.",
        "expected_outcome": "The output should retain exact parity.",
        "rollback": "Retain the original execution configuration.",
    }
    url = "/api/acquisition-learning-proposals"
    assert client.post(url, headers=F, json={**body, "pairs": [pairs[0], pairs[0]]}).status_code == 409
    assert client.post(url, headers=F, json={**body, "pairs": [
        {"baseline_id": after, "candidate_id": before} for before, after in zip(baseline, candidate)
    ]}).status_code == 409
    change = {"kind": "RULE", "component_id": "acquisition:hold",
              "baseline_sha256": "a" * 64, "candidate_sha256": "b" * 64}
    invalid = client.post(url, headers=F, json={**body, "revision": {
        **change, "candidate_sha256": change["baseline_sha256"],
    }})
    assert invalid.status_code == 409
    changed_proposal = client.post(url, headers=F, json={**body, "revision": change})
    assert changed_proposal.status_code == 200, changed_proposal.text
    changed_id = changed_proposal.json()["id"]
    memory = client.get(f"{url}/{changed_id}", headers=A).json()["memory_views"]
    assert memory["procedural"]["revision"] == {**change, "evidence_status": "DECLARED_UNVERIFIED"}
    assert not memory["procedural"]["promotion_authorized"]
    assert client.post(url, headers=F, json={**body, "revision": change}).json()["replay"]
    response = client.post(url, headers=F, json=body)
    assert response.status_code == 200
    assert response.json()["id"] != changed_id
    saved = response.json()
    assert saved["proposal"]["observed_result"] == "EXACT_OUTPUT_PARITY"
    assert sum(case["eligible_records"] for case in saved["proposal"]["comparisons"]) == 20
    review = {"decision": "VALIDATE_REHEARSAL", "rationale": "Verified both controlled replay cases."}
    review_url = f'{url}/{saved["id"]}/review'
    assert client.post(review_url, headers=F, json=review).status_code == 403
    accepted = client.post(review_url, headers=A, json=review).json()
    assert not accepted["replay"] and not accepted["review"]["promotion_authorized"]
    assert client.post(review_url, headers=A, json=review).json()["replay"]
    assert client.post(review_url, headers=A, json={**review, "decision": "REJECT"}).status_code == 409

    project_results = acquisition_runs.pf.result_rows

    def changed_results(*args):
        results = project_results(*args)
        results[0]["reason"] = "Controlled output regression"
        return results

    with monkeypatch.context() as patch:
        patch.setattr(acquisition_runs.pf, "result_rows", changed_results)
        changed = execute()
    regression = client.post(url, headers=F, json={**body, "pairs": [
        {"baseline_id": before, "candidate_id": after} for before, after in zip(baseline, changed)
    ]}).json()
    assert regression["proposal"]["observed_result"] == "OUTPUT_REGRESSION"
    regression_url = f'{url}/{regression["id"]}/review'
    assert client.post(regression_url, headers=A, json=review).status_code == 409
    rejection = client.post(regression_url, headers=A, json={**review, "decision": "REJECT"})
    assert rejection.status_code == 200 and not rejection.json()["review"]["promotion_authorized"]

    historical_url = f'{url}/{regression["id"]}'
    assert client.get(historical_url, headers=O).status_code == 403
    historical = client.get(historical_url, headers=A)
    assert historical.headers["Cache-Control"] == "private, no-store"
    assert historical.json()["review"]["decision"] == "REJECT"
    memory = historical.json()["memory_views"]
    assert set(memory) == {"working", "semantic", "episodic", "procedural", "predictive"}
    assert memory["working"]["review_state"] == "REJECT"
    assert len(set(memory["semantic"]["frozen_input_sha256"])) == 2
    assert memory["episodic"]["observed_comparison"] == "OUTPUT_REGRESSION"
    assert sum(case["eligible_records"] for case in memory["episodic"]["pairs"]) == 20
    assert memory["predictive"]["expected_outcome"] == body["expected_outcome"]
    assert not memory["procedural"]["promotion_authorized"]
    corrected = client.post(url, headers=F, json={**body, "previous_proposal_id": regression["id"]}).json()
    assert corrected["proposal"]["previous_proposal_id"] == regression["id"]
    assert client.post(url, headers=F, json={**body, "previous_proposal_id": regression["id"]}).json()["replay"]
    assert client.get(f'{url}/{corrected["id"]}', headers=A).json()["review"] is None
    assert client.get(historical_url, headers=A).json() == historical.json()


def test_learning_outcomes_keep_source_reported_cash_separate():
    from datetime import date

    run = step(start(size=10).json()).json()
    base = f'/api/acquisition-runs/{run["id"]}'
    batch = client.post(base + "/batches/0/learning-episode", headers=F).json()
    parcels = client.get(base + "/properties", headers=F, params={"limit": 11}).json()["items"]
    url = f'/api/acquisition-learning-episodes/{batch["id"]}/outcomes'
    body = {
        "parcel_key": parcels[0]["parcel_key"], "outcome": "CLOSED", "observed_on": date.today().isoformat(),
        "source_ref": "fixture://settlement/rev-1", "source_revision_sha256": "a" * 64,
        "excerpt": "Fixture settlement reports a cash amount.", "reported_cash_cents": 12345,
    }
    assert client.post(url, headers=O, json=body).status_code == 403
    assert client.post(url, headers=F, json={**body, "parcel_key": parcels[10]["parcel_key"]}).status_code == 404
    assert client.post(url, headers=F, json={**body, "outcome": "PENDING"}).status_code == 409
    pending = client.post(url, headers=F, json={**body, "outcome": "PENDING", "reported_cash_cents": None})
    assert pending.status_code == 200
    closed = client.post(url, headers=F, json=body).json()
    assert closed["observation"]["reported_cash_cents"] == 12345
    assert closed["observation"]["realized_cash_cents"] is None
    assert client.post(url, headers=F, json=body).json() == {**closed, "replay": True}
    assert client.get(url, headers=O).status_code == 403
    history = client.get(url, headers=A).json()
    assert [item["observation"]["reported_outcome"] for item in history["observations"]] == ["PENDING", "CLOSED"]
    assert all(item["observation"]["evidence_state"] == "SOURCE_REPORTED" for item in history["observations"])
    review_url = f'{url}/{closed["id"]}/review'
    ledger = {"ledger_ref": "fixture://ledger/rev-1", "ledger_sha256": "b" * 64, "ledger_cash_cents": 12345}
    assert client.post(review_url, headers=F, json=ledger).status_code == 403
    assert client.post(review_url, headers=A, json={**ledger, "ledger_sha256": "a" * 64}).status_code == 409
    review = client.post(review_url, headers=A, json=ledger).json()["review"]
    assert review["disposition"] == "AMOUNTS_MATCH" and review["reconciled_reported_cash_cents"] == 12345
    assert client.post(review_url, headers=A, json=ledger).json()["replay"]
    alternative = client.post(url, headers=F, json={**body, "source_revision_sha256": "c" * 64}).json()
    mismatch = client.post(f'{url}/{alternative["id"]}/review', headers=A,
                           json={**ledger, "ledger_cash_cents": 12344}).json()["review"]
    assert mismatch["disposition"] == "AMOUNTS_CONFLICT" and mismatch["reconciled_reported_cash_cents"] is None
    outcomes = {item["id"]: item for item in client.get(url, headers=A).json()["observations"]}
    assert outcomes[closed["id"]]["review"] == review
    assert outcomes[closed["id"]]["observation"]["realized_cash_cents"] is None
    observed = client.post(url, headers=F, json={**body, "source_revision_sha256": "d" * 64}).json()
    journal = client.post("/api/ledger", headers=F, json={
        "domain": "COMMERCIAL", "entity": "Fixture Commercial Entity",
        "debit_account": "Cash", "credit_account": "Owner equity", "cents": 12345,
        "evidence": f"Local reconciliation fixture\noutcome_sha256:{observed['id']}",
    }).json()
    entries = client.get("/api/ledger", headers=A, params={"domain": "COMMERCIAL"}).json()["entries"]
    entry = next(item for item in entries if item["id"] == journal["id"])
    attached = {"ledger_ref": f"app-ledger:{entry['id']}", "ledger_sha256": acquisition_runs.sha(entry),
                "ledger_cash_cents": 12345}
    app_review_url = f'{url}/{observed["id"]}/review'
    assert client.post(app_review_url, headers=A, json={**attached, "ledger_cash_cents": 12344}).status_code == 409
    assert client.post(app_review_url, headers=A, json={**attached, "ledger_sha256": "e" * 64}).status_code == 409
    app_review = client.post(app_review_url, headers=A, json=attached).json()["review"]
    assert app_review["ledger_evidence_scope"] == "VERIFIED_APP_SIMULATION_JOURNAL"
    assert app_review["reconciled_reported_cash_cents"] == 12345
    assert not app_review["promotion_authorized"]


def test_dispatch_outbox_hides_leased_tasks_and_recovers_after_expiry(monkeypatch):
    run = start(size=10).json()
    base = f'/api/acquisition-runs/{run["id"]}'
    task_id, lease_id, replacement_id = (str(uuid.uuid4()) for _ in range(3))
    dispatch_url = "/api/acquisition-worker-dispatch"

    def dispatch():
        response = client.get(dispatch_url, headers=A, params={"limit": 100})
        assert response.headers["Cache-Control"] == "private, no-store"
        return {row["task_id"]: row for row in response.json()["tasks"]}

    assert client.get(dispatch_url, headers=O).status_code == 403
    assert client.post(base + "/worker-task", headers=F, json={"task_id": task_id, "batches": 1}).status_code == 200
    assert dispatch()[task_id]["remaining_batches"] == 1

    def claim(identifier):
        return client.post(base + "/worker-lease", headers=F, json={
            "lease_id": identifier, "task_id": task_id, "batches": 1, "seconds": 5,
        })

    granted = claim(lease_id).json()
    assert task_id not in dispatch()
    assert claim(replacement_id).status_code == 409
    from backend.core import acquisition_leases
    monkeypatch.setattr(acquisition_leases.time, "time", lambda: granted["expires_at"] + 1)
    assert dispatch()[task_id]["run_version"] == run["version"]
    assert claim(replacement_id).status_code == 200
    assert client.post(base + "/step", headers=F, json={
        "version": run["version"], "action": "advance", "lease_id": replacement_id,
    }).status_code == 200
    assert task_id not in dispatch()


@pytest.mark.parametrize("reverse_creation_order", [False, True])
def test_learning_comparison_rejects_older_run_captured_later(reverse_creation_order):
    first = start(size=10).json()
    second = start(size=10).json()
    earlier, later = (second, first) if reverse_creation_order else (first, second)
    older = step(earlier).json()
    newer = step(later).json()

    def capture(run):
        endpoint = f'/api/acquisition-runs/{run["id"]}/batches/0/learning-episode'
        response = client.post(endpoint, headers=F)
        assert response.status_code == 200, response.text
        return response.json()["id"]

    baseline = capture(newer)
    candidate = capture(older)
    response = client.post("/api/acquisition-learning-proposals", headers=F, json={
        "pairs": [{"baseline_id": baseline, "candidate_id": candidate},
                  {"baseline_id": baseline, "candidate_id": candidate}],
        "rationale": "Test execution chronology independently of capture order.",
        "expected_outcome": "An older run is rejected even when captured later.",
        "rollback": "Keep the frozen baseline.",
    })
    assert response.status_code == 409
    assert "Require a later run and capture" in response.json()["detail"]
