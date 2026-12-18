import io,json
import pytest
from openpyxl import Workbook
from datetime import datetime

def preview(client,auth,file,kind='auto',name='uji.csv'):
    result=client.post('/api/imports/preview',headers=auth('admin'),data={'import_type':kind},files={'file':(name,file)})
    assert result.status_code==200,result.text
    return result.json()


def save(client,auth,p):
    return client.post('/api/imports/commit',headers=auth('admin'),data={
        'file_token':p['file_token'],'import_type':p['import_type'],'mapping_json':json.dumps(p['mapping'])
    })


def test_full_file_and_replay(client,auth):
    s='tgl;kode obat;jumlah;id transaksi\n'
    s+=''.join(f'02/01/2026;TEST-AML;2.0;new-test-{i}\n' for i in range(210))
    s+='02/01/2026;TEST-AML;2;new-test-0\n02/01/2026;TEST-AML;2.7;broken\n'
    p=preview(client,auth,s.encode())
    assert p['valid_preview']==210 and p['duplicates']==1 and p['invalid']==1
    assert '420 unit' in p['summary']
    assert save(client,auth,p).json()['inserted']==210
    assert save(client,auth,p).status_code==404
    assert preview(client,auth,s.encode())['duplicates']==211


def test_excel(client,auth):
    wb=Workbook()
    wb.active.append(['tanggal','suhu','hujan','kelembapan'])
    wb.active.append([datetime(2030,1,3),25.4,0,85])
    out=io.BytesIO()
    wb.save(out)
    p=preview(client,auth,out.getvalue(),name='cuaca.xlsx')
    assert p['import_type']=='weather' and '03/01/2030' in p['summary']
    assert save(client,auth,p).json()['inserted']==1


def test_new_master_stock(client,auth):
    p=preview(client,auth,b'kode,nama,harga,stok pengaman\nCB-22,Coba,1000,2\ncb-22,Coba,1000,2\nCB-33,Bad,-20,3\n')
    assert p['import_type']=='medicines'
    assert p['invalid']==1 and p['duplicates']==1
    assert save(client,auth,p).json()['inserted']==1
    q=preview(client,auth,b'kode,stok sistem,stok fisik\nCB-22,50,44\n')
    assert q['import_type']=='inventory' and 'Selisih -6' in q['summary']
    assert save(client,auth,q).json()['inserted']==1


def test_cancel(client,auth):
    p=preview(client,auth,b'kode,nama,harga\nBBB,B,100\n')
    assert client.delete('/api/imports/preview/medicines/'+p['file_token'],headers=auth('admin')).status_code==200
    assert save(client,auth,p).status_code==404
