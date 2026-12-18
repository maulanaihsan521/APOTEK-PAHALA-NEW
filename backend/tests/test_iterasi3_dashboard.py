"""Verifikasi terhadap periode penjualan, prakiraan dan cakupan draf."""
from datetime import date, timedelta
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from app.ml import service
from app.services.dashboard_service import _forecast_summary


def run(start, values):
    return Obj(start_date=start, results=[
        Obj(week_number=i+1, target_date=start + timedelta(weeks=i),
            kind='forecast', predicted_value=value)
        for i, value in enumerate(values)
    ])


@pytest.mark.parametrize('weeks',[4,12,52])
def test_same_period_for_kpi_and_chart(client,auth,weeks):
    r = client.get('/api/dashboard/overview',params={'weeks': weeks, 'end':'2026-11-11'},headers=auth('admin'))
    assert r.status_code == 200
    data=r.json()
    assert sum(data['trend']['actual']) == data['kpis']['demand'] > 0
    assert len(data['trend']['actual']) == weeks+1
    for i in (0,-1):
        assert data['trend']['labels'][i].endswith('*')
        assert data['trend']['predicted'][i] is None


def test_historical_filter(client,auth):
    r=client.get('/api/dashboard/overview',params={'start':'2026-10-05','end':'2026-10-11'},headers=auth('admin'))
    data=r.json()
    assert data['trend']['weeks']==['2026-10-05']
    assert data['trend']['actual']==[data['kpis']['demand']]
    assert not data['trend']['labels'][0].endswith('*')


def test_reversed_bounds(client,auth):
    assert client.get('/api/dashboard/overview',params={'start':'2026-10-11','end':'2026-10-05'},headers=auth('admin')).status_code==422


def test_no_predictions():
    result=_forecast_summary({})
    assert result['total'] is None and result['weeks']==[]


def test_different_calendar_weeks_not_added():
    runs={1:run(date(2025,12,29),[4,4]),2:run(date(2026,1,5),[8,9])}
    assert _forecast_summary(runs)['total'] is None


def test_short_horizon_is_not_zero_demand():
    start=date(2025,12,29)
    result=_forecast_summary({1:run(start,[1,2,3,4]),2:run(start,[5,6])})
    assert result['horizon']==2 and result['total']==14
    assert result['end']=='2026-01-11'


def test_incomplete_forecast_cannot_fund_full_period(monkeypatch):
    monkeypatch.setattr(service,'latest_run',lambda *a,**kw:run(date(2026,1,5),[1,2,3]))
    assert service.forecast_for(Mock(),1,4)==(0.0,None)
