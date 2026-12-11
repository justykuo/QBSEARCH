# TorrentSearch (qBittorrent 插件整合搜尋器)

基於 [qbittorrent/search-plugins Unofficial Search Plugins Wiki](https://github.com/qbittorrent/search-plugins/wiki/Unofficial-search-plugins) 與 qBittorrent `nova3` 插件架構打造的 Windows 桌面搜尋程式。

## 功能特色

- **自動同步 Wiki 公開插件**：自動解析 `Unofficial-search-plugins.mediawiki` 的「Plugins for Public Sites」表格，篩選標記正常（✔ 且無 ✖ / ❗）的公開插件，自動處理同名分支（依最新更新日期與版本擇優下載、失敗時自動備援）並於隔離環境驗證 Python 相容性。
- **qBittorrent `nova3` 相容執行環境**：完整支援 `helpers.py`、`novaprinter.py`、`socks.py` 與各插件獨立子程序執行，避免個別網站卡死或異常影響主程式。
- **Windows 桌面介面 (GUI)**：
  - 即時串流顯示各引擎搜尋結果，支援結果關鍵字過濾、最低做種數過濾、依 InfoHash 去重、多欄位排序。
  - 左側引擎清單可搜尋與個別勾選，並顯示即時回傳筆數與健康狀態。
  - 雙擊結果即可開啟磁力連結（交由 qBittorrent 等預設 BT 軟體處理）或自動下載 `.torrent` 檔案。
  - 支援單選或多選（`Ctrl` / `Shift` / `Ctrl+A`）種子結果後一鍵**產生磁力連結**，會自動將 `.torrent` 種子檔解析轉換為磁力連結，並支援批次複製、匯出 `.txt` 與開啟 BT 軟體。
  - 內建「插件管理」分頁，支援一鍵更新 Wiki 插件、加裝官方插件、單獨安裝/移除與本機健康檢查。
  - 支援設定單一插件逾時、並發數與 SOCKS5 / HTTP 代理伺服器。

## 快速開始

### 1. 直接啟動桌面程式
雙擊專案目錄中的 `TorrentSearch.bat`，或在終端機執行：

```powershell
.venv\Scripts\python.exe main.py
```

首次啟動若尚未安裝任何插件，程式會自動從 GitHub Wiki 下載並驗證所有正常公開站點插件。

### 2. 命令列模式 (CLI)

同步所有正常公開插件：
```powershell
.venv\Scripts\python.exe main.py --sync-only
```

同步時一併安裝官方插件：
```powershell
.venv\Scripts\python.exe main.py --sync-only --include-official
```

命令列搜尋測試：
```powershell
.venv\Scripts\python.exe main.py --search "ubuntu" --cat all --timeout 15 --limit 20
```

### 3. Windows 安裝包與重新打包

- **使用安裝包**：解壓縮 `dist\TorrentSearch-Installer-1.0.0.zip`（或直接開啟 `dist\TorrentSearch-Installer-1.0.0\`）後雙擊 `Install.bat`，即可免管理員權限、免預先安裝 Python，自動安裝至 `%LOCALAPPDATA%\Programs\TorrentSearch`、建立開始功能表與桌面捷徑，並登錄至 Windows「已安裝的應用程式」（可透過 `Uninstall.bat` 解除安裝）。程式使用官方數位簽章的 Python 可攜式執行環境並內附同步好的公開插件，設定與插件資料儲存於 `%LOCALAPPDATA%\TorrentSearch`。
- **重新建置安裝包**：
```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1
```

## 注意事項與安全性提醒

- 非官方搜尋插件皆由社群開發維護，來源為各作者公開 GitHub/網站；程式在下載時會自動檢查 Python 語法與結構，並將異常插件預設停用，但仍建議僅啟用您信任的站點插件。
- 部分公開站點可能因地區封鎖或 Cloudflare 防護導致無法連線或逾時，可在「設定」中調整逾時秒數或填入代理伺服器（例如 `socks5h://127.0.0.1:1080`）。
