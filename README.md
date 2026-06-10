# ClaudeUsage

Windows 系統匣小工具，即時監控 Claude Code（Pro / Max 訂閱）的剩餘用量。

不用再切回終端機打 `/usage`——session 與每週額度的使用率直接顯示在螢幕角落，快超標時主動跳通知提醒。

## 功能

- **系統匣圖示**：直接畫出 5 小時 session 使用率數字，顏色隨用量變化（綠 <60%、黃 60–85%、紅 ≥85%），滑鼠懸停顯示完整資訊與重置時間
- **懸浮顯示窗**：永遠置頂的小長條，直接顯示 `S 33%  W 11%`，不用懸停就能看到；可拖曳到任意位置（位置會記住）、右鍵隱藏、從系統匣選單重新開啟
- **用量提醒**：session 或週用量達 **80%** 與 **95%** 時各跳一次 Windows 通知（每個重置週期重新計算）
- **每 60 秒自動更新**，右鍵選單可手動立即更新
- **單一實例保護**：重複執行不會開出第二份

## 運作原理

工具讀取本機 Claude Code 登入後留下的 OAuth token（`~/.claude/.credentials.json`），向 Anthropic 的用量端點發出查詢，取得與 Claude Code 內建 `/usage` 指令完全相同的官方數據：

- `five_hour`：目前 5 小時 session 的使用率與重置時間
- `seven_day`：本週額度的使用率與重置時間

**完全唯讀**：只讀取憑證檔、只對 `api.anthropic.com` 發 GET 請求。不寫入 `~/.claude` 下的任何檔案、不主動刷新 token（那是 Claude Code 自己的工作）、token 不會送往 Anthropic 以外的任何地方。

## 需求

- Windows 10 / 11
- 已安裝 [Claude Code](https://claude.com/claude-code) 並以**訂閱帳號**登入過（`/login`）
- 從原始碼執行需 Python 3.10+；用打包好的 exe 則不需要

## 安裝與使用

### 方法一：從原始碼執行

```powershell
git clone https://github.com/pigbaby1231/windows-claude-usage.git
cd windows-claude-usage
pip install -r requirements.txt
pythonw claude_usage_tray.pyw
```

### 方法二：自行打包成單一 exe

```powershell
pip install -r requirements.txt pyinstaller
pyinstaller --onefile --noconsole --name ClaudeUsage claude_usage_tray.pyw
# 成品在 dist\ClaudeUsage.exe，複製到任何電腦皆可直接執行（該電腦需登入過 Claude Code）
```

> 自行打包的 exe 沒有數位簽章，第一次執行時 Windows SmartScreen 可能警告，
> 點「其他資訊 → 仍要執行」即可。

### 開機自動啟動

`Win + R` 輸入 `shell:startup`，把 `ClaudeUsage.exe`（或 `claude_usage_tray.pyw`）的捷徑放進去。

## 設定檔

懸浮窗的位置與開關狀態存在：

```
%APPDATA%\ClaudeUsage\config.json
```

刪除此檔即可重置為預設（懸浮窗開啟、貼齊右下角）。

## 已知限制

- 用量端點屬於 Anthropic **未公開文件的內部 API**（Claude Code 的 `/usage` 也是用它），格式若改版工具會顯示灰色「?」，需配合更新
- token 過期且 Claude Code 尚未刷新時，圖示會變灰並提示「開一次 Claude Code 即可刷新」——這是正常行為，不是 bug
- 僅支援 Windows（系統匣與通知皆使用 Windows 專屬機制）
- 顯示的是訂閱方案的額度使用率；API pay-as-you-go 帳號不適用

## 免責聲明

本工具為社群作品，與 Anthropic 無關。依賴未公開的內部端點，隨時可能因官方改版而失效。
