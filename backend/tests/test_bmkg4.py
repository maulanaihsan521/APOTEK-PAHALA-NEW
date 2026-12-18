from datetime import datetime, timedelta
import httpx
import pytest
from app.services import bmkg


def feed(*entries):
    return {"lokasi": {"adm4": bmkg.ADM4}, "data":[{"cuaca":[list(entries)]}]}


def test_slots_local_time_and_missing_rain():
    day = datetime(2026,12,19).date()
    base = {"utc_datetime":"2026-12-18 18:00:00","t":"23,5","hu":94,"weather_desc":"Berawan"}
    days = bmkg.parse(feed(base,base,{"local_datetime":"2026-12-19 09:00:00","t":27,"hu":"NaN","tp":0}),day)
    assert days == [dict(date="2026-12-19",low=23.5,high=27,humidity=94,condition="Berawan",rainfall=None,slots=2)]


@pytest.mark.parametrize("payload", [
    {}, feed({"t":"nan","local_datetime":"2026-12-19 02:00:00"}),
    feed({"t":25,"local_datetime":"2026-12-15 09:00:00"}),
    {"lokasi":{"adm4":"other"},"data":[]}
])
def test_reject_invalid(payload):
    with pytest.raises(ValueError):
        bmkg.parse(payload,datetime(2026,12,19).date())


def test_retry_cache_and_throttle(monkeypatch,tmp_path):
    today=datetime.now(bmkg.WIB).date()
    monkeypatch.setattr(bmkg,"CACHE",tmp_path/"data.json")
    monkeypatch.setattr(bmkg,"_last_attempt",None)
    monkeypatch.setattr(bmkg,"_failed",False)
    calls=[]
    def online(url,**kwargs):
        calls.append(kwargs['params'])
        return httpx.Response(200,request=httpx.Request("GET",url),
            json=feed({"t":26,"local_datetime":f"{today} 08:00:00","tp":0}))
    monkeypatch.setattr(httpx,"get",online)
    assert bmkg.sync()["state"]=="online"
    assert bmkg.sync(force=True)["days"][0]["rainfall"]==0
    assert calls == [{"adm4":bmkg.ADM4}]
    monkeypatch.setattr(bmkg,"_last_attempt",None)
    def offline(*args,**kwargs):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(httpx,"get",offline)
    assert bmkg.sync(force=True)["state"]=="cached"
    bmkg.CACHE.write_text("broken")
    assert bmkg.status()["state"]=="offline"


def test_read_only_staff(client,auth):
    assert client.get("/api/weather/bmkg/status").status_code in (401,403)
    assert client.get("/api/weather/bmkg/status",headers=auth('petugas')).status_code==200
    assert client.post("/api/weather/bmkg/banjar",headers=auth('petugas')).status_code==403
