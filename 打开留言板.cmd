@echo off
chcp 65001 >nul
title Daughter - Local Board
call "%~dp0board.cmd" serve --open
if errorlevel 1 pause
