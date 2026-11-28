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

On native Windows with PowerShell 7, start both servers from the repository root:

```powershell
pwsh -File scripts/dev-windows.ps1
```

The launcher waits for the API and frontend to be ready, prints the acquisition URL, and stops both processes on exit. Use `-Python` to point to a virtual environment interpreter or `-Port` to change the frontend port.

Open `http://127.0.0.1:3000/acquisition`, select CPU reference, create a run and run the pipeline. All four records remain on research hold.

### Enable the Seminole research snapshot

Start the public checkout in sample mode as shown above. In the API process, also set `BR_SEMINOLE_RESEARCH_ARCHIVE` to the absolute path of an authorized local copy of the FDOR 2026 Seminole final NAL ZIP. Restart the API and select the Seminole research source in Acquisition Control. Use an isolated local database for research. The archive is verified before intake. Unit and building counts are assessor-reported. QGIS bulk export is disabled for this source.
