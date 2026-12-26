@echo off
rem Used by the scheduled task. Updates Everyone, then Members. No pause, so it closes by itself.
title Constant Contact sync - scheduled (do not close)
cd /d "%~dp0"
python tfc_sync.py --list everyone
python tfc_sync.py --list members
