@echo off
rem One click for the level 4 dry run: newest main, the default scenario (all five vehicles), a new C:\evidence\dry-<date>-<time>.
rem Extra run.py options pass through, e.g.  dryrun.cmd --probe
setlocal
cd /d "%~dp0..\..\..\.." || exit /b 1
git pull --ff-only || (echo git pull failed: commit or stash local changes, then run again & exit /b 1)
cd extensions\warehouse.simulator || exit /b 1
"%CD%\..\..\storefront\backend\venv\Scripts\python.exe" -B tools\dryrun\run.py %*
