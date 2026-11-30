@echo off
setlocal
rem Clear only known browser cache folders under the selected work directory.
rem Usage: clean_cache.bat [work-folder]
rem If no folder is given, use the directory containing this script.
echo ============================================================
echo  Clear browser cache folders (cookies and sessions are kept)
echo  Close browser windows opened by the scripts before continuing.
echo ============================================================
echo.

if "%~1"=="" (
  set "BASE=%~dp0"
) else (
  set "BASE=%~1"
)
for %%I in ("%BASE%") do set "BASE=%%~fI"

if not exist "%BASE%\" (
  echo Folder not found: "%BASE%"
  pause
  exit /b 1
)

echo Work folder: "%BASE%"
echo.
for %%P in (browser_profile whl_profile msc_profile zim_profile cma_profile) do (
  if exist "%BASE%\%%P\" (
    echo Cleaning %%P ...
    for %%D in ("component_crx_cache" "extensions_crx_cache" "GPUPersistentCache" "GrShaderCache" "ShaderCache" "Crashpad" "BrowserMetrics" "OptimizationGuideModelsManifest" "segmentation_platform" "Safe Browsing" "DawnGraphiteCache" "DawnWebGPUCache" "GraphiteDawnCache") do call :remove_cache "%BASE%\%%P\%%~D"
    for %%D in ("Cache" "Code Cache" "GPUCache" "DawnGraphiteCache" "DawnWebGPUCache" "GraphiteDawnCache" "Service Worker\CacheStorage" "Service Worker\ScriptCache") do call :remove_cache "%BASE%\%%P\Default\%%~D"
  ) else (
    echo %%P: not found - skipped
  )
)
echo.
echo Done. Cookies and sessions were not touched.
pause
exit /b 0

:remove_cache
if exist "%~1\" (
  rmdir /s /q "%~1" 2>nul
  if exist "%~1\" (
    echo    could not delete "%~1" - close Chrome and try again.
  ) else (
    echo    deleted "%~1"
  )
)
exit /b 0
