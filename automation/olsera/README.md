# Olsera ke Loyalink tanpa Open API

Jalankan di satu komputer Windows yang selalu menyala. Worker membaca laporan **Rincian Penjualan** pada periode default dashboard, dengan filter **Telah Bayar**, setiap lima menit. Sumbernya tabel yang terlihat di browser. Tidak ada klik Excel atau pemakaian endpoint internal Olsera.

## Instalasi pertama

Dari folder ini, di PowerShell dengan Python 3.10+:

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\python sync.py --login
.\.venv\Scripts\python sync.py --once
```

Pilih Jners Millecrepe & Cakes saat login. Profil browser khusus dan database SQLite tersimpan di folder pengguna Windows, di .loyalink-olsera. Jalankan ulang --login bila sesi berakhir. Tutup worker sebelum login ulang.

## Google Sheets

Aktifkan Google Sheets API dan Google Drive API untuk service account khusus. Beri email service account akses Editor hanya pada spreadsheet tujuan. Simpan JSON kredensial di luar repo. Set environment variable pengguna Windows GOOGLE_APPLICATION_CREDENTIALS ke path JSON dan LOYALINK_SHEET_ID ke ID spreadsheet. Buka PowerShell baru agar konfigurasi terbaca. Tanpa ID spreadsheet, worker hanya menulis SQLite.

Worker membuat tab OlseraReportSync. Gunakan satu worker per sheet dan biarkan tab tersebut dikelola worker. Data lain di workbook tidak ditimpa. Retur disimpan sebagai record tersendiri, termasuk nominal negatif dari laporan. Tidak ada pemberian poin otomatis.

## Otomatis saat komputer menyala

Dari akun Windows yang dipakai untuk login Olsera, jalankan perintah berikut di folder ini untuk memulai worker dan menjadwalkannya kembali setiap logon.

```powershell
$root = (Get-Location).Path
$act = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\python.exe" -Argument 'sync.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'Loyalink Olsera Sync' -Action $act -Trigger $trigger -Settings $settings -User "$env:USERDOMAIN\$env:USERNAME"
Start-ScheduledTask -TaskName 'Loyalink Olsera Sync'
```

Selama akun Windows login dan mesin online, worker melakukan polling tanpa interaksi. Periode mengikuti tanggal default Olsera. Data yang terlewat ketika mesin mati melewati pergantian hari atau koreksi pada tanggal lama perlu direkonsiliasi terpisah. Gunakan transaksi dari database atau tab ini untuk analisis setelah mencocokkan jumlah dan total dengan laporan POS.
