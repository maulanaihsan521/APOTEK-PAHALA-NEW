import json


def test_automatic_inventory(client,auth):
    headers=auth("admin")
    def preview(text,kind="auto",name="obat.csv"):
        r=client.post("/api/imports/preview",headers=headers,data={"import_type":kind},
                      files={"file":(name,text.encode())})
        assert r.status_code==200,r.text
        return r.json()
    def commit(p):
        r=client.post("/api/imports/commit",headers=headers,data={
            "import_type":p["import_type"],"file_token":p["file_token"],"mapping_json":json.dumps(p["mapping"]),
            "original_name":"stok.csv","automatic":"true"})
        assert r.status_code==200,r.text
        return r.json()
    entry=preview("kode,nama,harga\nCB-160,Uji,10000\n")
    assert entry["autosave_safe"] and commit(entry)["inserted"]==1
    inv="kode,stok sistem,stok fisik,tanggal opname\nCB-160,7,6,2025-07-01\n"
    assert commit(preview(inv))["inserted"]==1
    assert commit(preview(inv.replace("7,6,2025","6,5,2024")))["inserted"]==0
    assert preview(inv)["duplicates"]==1
    assert client.get("/api/imports/history",headers=headers).json()[0]["file_name"]=="stok.csv"
    rows="tanggal,kode,jumlah\n2025-01-01,CB-160,3\n"
    assert not preview(rows,name="pembelian.csv")["autosave_safe"]
    assert not preview("tanggal,kode,jumlah,jenis\n2025-01-01,CB-160,1,retur\n")["autosave_safe"]
    assert not preview("kode,nama,harga,stok sistem,stok fisik\nA,Uji,10,10,8\n")["autosave_safe"]
