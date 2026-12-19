"""Ringkasan lokal per unggahan tanpa menulis ulang transaksi operasional."""
from datetime import timedelta
from collections import Counter

WEEK = timedelta(days=7)


def aggregate(state):
    ends = [day + timedelta(days=6-day.weekday()) if kind=="Mingguan" else day
            for kind,day in state.last.items() if state.groups.get(kind)]
    if not ends:
        return {}
    end = max(ends)
    monday = end - timedelta(days=end.weekday())
    result = {}
    for length in (4,12,52):
        weeks = [monday-i*WEEK for i in reversed(range(length))]
        actual = [0.] * length
        revenue = 0.
        priced = True
        rows = []
        for kind,group in state.groups.items():
            for code,values in group.items():
                if len(state.units[kind,code])>1:
                    continue
                amounts = state.money[kind][code]
                series = [values[w] for w in weeks]
                for i,w in enumerate(weeks):
                    if w in values:
                        actual[i] += series[i]
                        if amounts.get(w) is None:
                            priced = False
                        else:
                            revenue += amounts[w]
                sold = sum(series)
                if sold > 0:
                    rows.append(dict(code=code,sold=round(sold,3),sparkline=series))
        rows.sort(key=lambda r:(-r["sold"],r["code"]))
        result[str(length)] = dict(
            period=dict(start=weeks[0].isoformat(),end=end.isoformat(),last_sale=end.isoformat()),
            kpis=dict(revenue=round(revenue,2) if priced else None,demand=round(sum(actual),3)),
            trend=dict(weeks=[w.isoformat() for w in weeks],actual=actual,
                       labels=["*" if w==monday and end.weekday()!=6 else "" for w in weeks]),
            top_medicines=rows[:5])
    return result


def overview(data,kind,entry,title,length):
    items = data["items"]
    window = data.get("overview",{}).get(str(length),{})
    indexed = {item["code"]:item for item in items}
    dates = Counter(item["start"] for item in items if item.get("pred"))
    start = max(dates) if dates else None
    selected = [item for item in items if item.get("pred") and item["start"]==start]
    summary = {"weeks":[],"medicine_count":len(selected),"active_count":len(items)}
    if selected:
        weeks = [dict(date=(start+i*WEEK).isoformat(),
                      value=round(sum(item["pred"][i] for item in selected),2)) for i in range(4)]
        summary.update(start=start.isoformat(),end=(start+4*WEEK-timedelta(days=1)).isoformat(),
                       weeks=weeks,total=round(sum(w["value"] for w in weeks),2))
    top = []
    for row in window.get("top_medicines",[]):
        item = indexed.get(row["code"],{})
        pred = item.get("pred") if item.get("start")==start else None
        top.append(dict(row,name=item.get("name") or row["code"],unit=item.get("unit",""),
                        predicted=sum(pred) if pred else None))
    stocks = [item.get("physical" if kind=="dbf" else "stock") for item in items]
    stock = dict(total=len(items),positive=sum(n is not None and n>0 for n in stocks),
                 empty=sum(n is not None and n<=0 for n in stocks),missing=stocks.count(None))
    stamps = [str(i.get("stamp") or i.get("opname")) for i in items if i.get("stamp") or i.get("opname")]
    stock["as_of"] = max(stamps,default=None)
    return dict(upload=dict(kind=kind,id=entry,title=title,forecasts=sum(dates.values()),
                            count=len(items),purchased=sum(bool(i.get("purchases")) for i in items)),
                period=window.get("period",{}),kpis=window.get("kpis",{}),
                trend=window.get("trend",{}),top_medicines=top,
                prediction_summary=summary,stock=stock)
