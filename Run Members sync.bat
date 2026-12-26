@echo off
title Constant Contact sync - Members
cd /d "%~dp0"
python tfc_sync.py --list members
rem Keep the window open when double-clicked; scheduled runs close on their own.
if defined SESSIONNAME pause
