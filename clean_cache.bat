@echo off
setlocal enabledelayedexpansion
rem ------------------------------------------------------------------
rem  Clears old Chrome cache in the 3 script profiles:
rem     browser_profile (ONE)   whl_profile (WHL)   msc_profile (MSC)
rem  Cookies, sessions and logins are NOT touched.
rem  Close all Chrome windows opened by the scripts before running.
rem ------------------------------------------------------------------
set "BASE=F:\Dropbox\CARGONET\My Automation"
if not exist "%BASE%\browser_profile" if exist "%~dp0browser_profile" set "BASE=%~dp0"
if not "%~1"=="" set "BASE=%~1"

echo Profiles folder: %BASE%
echo.

for %%P in (browser_profile whl_profile msc_profile zim_profile) do (
  if exist "%BASE%\%%P" (
    set "N=0"
    for %%D in (component_crx_cache extensions_crx_cache GPUPersistentCache GrShaderCache ShaderCache Crashpad BrowserMetrics OptimizationGuideModelsManifest segmentation_platform "Safe Browsing" DawnGraphiteCache DawnWebGPUCache GraphiteDawnCache) do (
      if exist "%BASE%\%%P\%%~D" (
        rmdir /s /q "%BASE%\%%P\%%~D" 2>nul
        if not exist "%BASE%\%%P\%%~D" (set /a N+=1) else echo    could not delete %%~D - is Chrome still open?
      )
    )
    for %%D in (Cache "Code Cache" GPUCache DawnGraphiteCache DawnWebGPUCache GraphiteDawnCache "Service Worker\CacheStorage" "Service Worker\ScriptCache") do (
      if exist "%BASE%\%%P\Default\%%~D" (
        rmdir /s /q "%BASE%\%%P\Default\%%~D" 2>nul
        if not exist "%BASE%\%%P\Default\%%~D" (set /a N+=1) else echo    could not delete Default\%%~D - is Chrome still open?
      )
    )
    echo %%P: !N! cache folder^(s^) deleted
  ) else (
    echo %%P: not found - skipped
  )
)
echo.
echo Done. Cookies and sessions were not touched.
pause
