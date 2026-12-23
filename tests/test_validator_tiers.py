# -*- coding: utf-8 -*-
"""Tier 3/4 smoke + negative-injection sanity (ported from the legacy suite)."""
import copy
import json

from yunzhi_workbench.core import route, session, validator as V
from yunzhi_workbench.paths import REAL_RUNS_JSON


def test_tier3_tier4_smoke_and_negative_injection():
    real = json.loads(REAL_RUNS_JSON.read_text(encoding='utf-8'))['runs']
    valid = [r for r in real if len(r.get('pointsList') or []) > 200]
    assert valid
    r0 = valid[0]
    st = V._parse_epoch(r0['recordStartTime'])
    et = V._parse_epoch(r0['recordEndTime'])
    real_obs = V.extract_run_observables(r0['pointsList'], int(r0['duration']), st, et)

    pts, meta = route.synth_points_real(
        session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, 6.2, 155.0, st,
        seed=4242, select_checkpoints=session.DEFAULT_DISLIKES)
    bundle = session.assemble_session_bundle(pts, meta, session.DEFAULT_POINTS, st, record_id='T3T4')
    syn_obs = V.extract_run_observables(
        [dict(c, point=c['point'], speed=c['speed'], runMileage=c['runMileage'],
              runTime=c['runTime'], runStep=c['runStep'], ts=c['ts'])
         for b in bundle['batches'] for c in b['cardPointList']],
        int(bundle['finish_payload']['duration']), st, et)
    t3 = V.check_tier3_statistics([real_obs], [syn_obs])
    assert t3 and isinstance(t3, dict)
    t4 = V.check_tier4_adversarial([real_obs], [bundle], [syn_obs])
    assert t4 and isinstance(t4, dict)

    # negative injection: mismatched manage count must fail Tier 1
    bad1 = copy.deepcopy(bundle)
    bad1['finish_payload']['recodeDislikes'] = '999'
    assert V.check_tier1_protocol(bad1, [])['passed'] is False

    # negative injection: inflated mileage must fail Tier 2 physics
    bad2 = copy.deepcopy(bundle)
    cards = [c for b in bad2['batches'] for c in b['cardPointList']]
    for c in cards[len(cards) // 2:]:
        c['runMileage'] = float(c['runMileage']) * 3.0
    for b in bad2['batches']:
        if b['cardPointList']:
            b['mileage'] = round(float(b['cardPointList'][-1]['runMileage']) - float(b['cardPointList'][0]['runMileage']), 2)
            b['times'] = int(b['cardPointList'][-1]['runTime']) - int(b['cardPointList'][0]['runTime'])
    t2 = V.check_tier2_physics(bad2, session.DEFAULT_FENCE, session.DEFAULT_POINTS, card_range_m=20.0)
    assert t2['passed'] is False
