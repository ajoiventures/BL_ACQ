# BL_ACQ
Black River

## Integrated workspace source snapshot

This branch contains the Next.js dashboard, FastAPI backend, and selected development tools and tests. It excludes local datasets, evidence files, the canonical ticket register, and source materials. Workflows that rely on those inputs require an authorized workspace before they can run.

Install JavaScript dependencies with `npm ci` and build the dashboard with `npm run build`. Install the API dependencies with `python -m pip install -r backend/requirements.txt`.

### Run the acquisition demo

After installing the Python and Node dependencies above, start the app on loopback. The demo uses four synthetic parcels and can run with the CPU. Use a separate SQLite file for the demo.

On macOS, Linux or WSL, run:

```sh
BR_SAMPLE_MODE=1 BR_DB=data/demo.db npm run dev
```

On native Windows, start the API in PowerShell:

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
$env:BR_SAMPLE_MODE = '1'
$env:BR_DB = 'data/demo.db'
$env:BR_FOUNDER_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:BR_PROXY_AUTH_MODE = 'local-founder'
Start-Job -ScriptBlock { python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 } -WorkingDirectory (Get-Location).Path
npm.cmd exec -- next dev --hostname 127.0.0.1 --port 3000
```

Open `http://127.0.0.1:3000/acquisition`, select CPU reference, create a run and run the pipeline. All four records remain on research hold.

### Enable the Seminole research snapshot

Start the public checkout in sample mode as shown above. In the API process, also set `BR_SEMINOLE_RESEARCH_ARCHIVE` to the absolute path of an authorized local copy of the FDOR 2026 Seminole final NAL ZIP. Restart the API and select the Seminole research source in Acquisition Control. Use an isolated local database for research. The archive is verified before intake. Unit and building counts are assessor-reported. QGIS bulk export is disabled for this source.
