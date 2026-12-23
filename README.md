# teamweb-booker

自動於指定時間，在 [禔姆 Web App（teamweb.sporetrofit.com）](https://teamweb.sporetrofit.com/) 預約運動中心場地的程式。
純 HTTP request 實作（不需瀏覽器），可在 Windows 上執行。

預設目標：**新竹 新科國民運動中心（`TMHK`）羽球場**，每天 **06:00（UTC+8）** 開放 3 天後的場地時，自動預約**連續 2 小時**，同場地優先。

> ⚠️ 本程式的登入與送單（`checkAllowBooking` / `reserveLocation`）是依網站前端 JS 實作，**尚未以真實帳號完成端到端驗證**。正式使用前，請先用 `--dry-run` 及一個冷門時段實測。
> 網站設有多項防機器人機制，使用前請自行評估是否符合網站使用條款。

---

## 功能

- 於指定時間（預設 06:00）準時送出預約，失敗時每次等待 `1 秒 + random(0.2~0.8) 秒` 重試，最多重試 3 次
- 一次預約連續多個時段（預設 2 小時），優先同一場地；不行時可跨場地拼湊
- **逐一查詢場地**（預設 C → D → B → A），查到有完整連續時段就立即預約，不再查其他場地
- 所有 HTTP 請求共用限速：請求起點至少間隔 1.1 秒，每次請求前另有 100～500ms 隨機等待（兩者取較晚時間）；排程到點後的首個請求省略隨機等待
- 遇到 HTTP 429 或網站限流訊息時，自動指數退避重試，並遵守 `Retry-After`
- 只訂到部分時段時，自動找其他場地補齊缺口（必要時才再查詢其他場地）
- 圖形驗證碼以 [ddddocr](https://github.com/sml2h3/ddddocr) 模型搭配 ONNX ReferenceEvaluator 自動辨識，不依賴 `onnxruntime`
- 開放前 `60 + random(0～20)` 秒開始登入準備、前 20 秒取得送單 token，06:00 開始預約流程
- `--dry-run` 模式：執行登入與預檢，但不真正送單
- 執行紀錄同時輸出到畫面與 `booking.log`

---

## Windows 免安裝版（不需 Python）

[下載最新版 Windows 免安裝 ZIP](https://github.com/fadeawaygod/teamweb-booker/releases/latest/download/teamweb-booker-windows-x64.zip)，**不需登入 GitHub**。
也可以在 [Releases 頁面](https://github.com/fadeawaygod/teamweb-booker/releases) 下載歷史版本。
請將 ZIP 的所有內容解壓縮到可寫入的資料夾，保留 `_internal`，不要只複製 EXE。

```bat
REM 建立設定檔，保留已有設定
teamweb-booker.exe setup

REM 檢查本機 OCR，不登入或預約
teamweb-booker.exe doctor

REM 互動模式；也可以直接雙擊 EXE
teamweb-booker.exe

REM 依 config.toml 排程預約
teamweb-booker.exe book
```

互動模式結束時（成功、失敗或取消）會等待按任意鍵再關閉視窗，方便查看結果與錯誤。
帶有 `book`、`setup` 等參數或輸入已重新導向時不等待，因此不影響工作排程器。

免安裝版包含 Python、依賴、OCR 模型及設定範例。帳號與預約設定保存在 EXE 旁的 `config.toml`，執行紀錄存入同處的 `booking.log`。
更新版本時保留自己的 `config.toml`，以新版本取代其他檔案。
Windows 工作排程器的程式改填 EXE 完整路徑，引數填 `book`。

推送 `main`、推送 `v*` 標籤或手動執行 workflow 都會建置 Windows x64 免安裝版。
只有通過測試及 EXE 實際 OCR 檢查的產物才會發布到公開 GitHub Releases。
`main` 的每次建置使用獨立的 `build-<run_id>` 版本；`v*` 標籤使用該標籤作為版本。
最新版的下載網址固定不變。較舊的 `main` 建置不會取代新版本；Actions 產物另保留 90 天作為備份。

## 從原始碼安裝（Windows）

需求：Python **3.11～3.15（64 位元）**。以下以 Python 3.15 為例。
OCR 使用 ONNX 內建的 ReferenceEvaluator，無需安裝 `ddddocr`、`onnxruntime` 或額外的 Python 版本。

1. 安裝 Python：<https://www.python.org/downloads/windows/>（安裝時勾選 *Add python.exe to PATH*）
2. 將本專案資料夾複製到 Windows，在該資料夾開啟命令提示字元
3. 建立虛擬環境並安裝：

```bat
py -3.15 -m venv .venv
.venv\Scripts\python main.py setup
```

`setup` 會安裝 `requirements.txt` 的套件、下載約 **52 MiB** 的 OCR 模型至專案的 `.models/`，並在 `config.toml` 不存在時，從 `config.example.toml` 複製一份。
模型固定上游版本並驗證 SHA-256，下載失敗或不完整的檔案不會寫入正式快取；之後使用本機快取，不需重複下載。
若只執行 `python -m pip install -r requirements.txt`，第一次啟動預約時也會在等待排程前準備模型；建議先執行 `setup`，確保模型已就緒。

已使用 Python 3.15、先前因 `onnxruntime` 安裝失敗的使用者，可更新專案後直接執行：

```bat
git pull
python main.py setup
python main.py
```

4. 編輯 `config.toml`，填入帳號密碼與目標

帳號密碼也可以用環境變數提供（優先於設定檔，避免明文存檔）：

```bat
setx TEAMWEB_USERNAME "your@email.com"
setx TEAMWEB_PASSWORD "your-password"
```

## 使用方式

所有操作都透過 `main.py`（以下 `python` 指 `.venv\Scripts\python`）。

### 互動模式（`python main.py`，不帶任何參數）

啟動後先以下表的預設值組出完整的預約內容並顯示摘要，詢問「依此資訊進行預約？(Y/n)」：

- `Y`（或直接 Enter）：直接依預設內容預約
- `n`：進入逐項詢問，依序詢問下表各項（直接按 Enter 沿用預設值），最後再確認一次；此時回答 `n` 則取消
- 若網站上找不到預設的場館 / 種類，直接進入逐項詢問

場館、種類、場地清單只向網站抓取一次，兩個流程共用。

| 項目 | 預設值 | 說明 |
|---|---|---|
| 場館 | 新科國民運動中心 | 從網站即時抓取清單，輸入編號 |
| 種類 | 羽球 | 該場館可預約的種類，輸入編號 |
| 日期 | 下一次 06:00 開放的日期 | 下一次執行日 +3 天；06:00 後到午夜前啟動 = 今天+4，00:00~06:00 啟動 = 今天+3 |
| 時間範圍 | `20-22` | 整點，格式 `HH-HH` |
| 時段數 | `2` | 連續幾小時；範圍比時段長時，依序嘗試範圍內每個起點（如 18-22 / 2 → 18-20、19-21、20-22） |
| 場地數 | `1` | 同一時段要訂幾面場，每面都是完整連續時段 |
| 執行時機 | 等到 06:00 | 或選擇立即執行；**日期已在可預約範圍內時不詢問，直接立即執行** |

場地查詢順序：新科羽球預設為 C → D → B → A（網站上若有不在此清單的場地，排在最後）；其他場館 / 種類為網站列表的反序。
帳號密碼從環境變數或 `config.toml` 讀取（環境變數優先），摘要中會顯示「帳號：xxx（已記憶）」或「（環境變數）」。
都沒有時會在確認預約內容**之後**詢問（密碼不顯示）；**登入成功後自動記憶到專案目錄的 `config.toml`**
（檔案不存在時由 `config.example.toml` 複製後填入，只改 `[account]` 的兩行，其他設定與註解保留），
之後互動模式與 `book` 模式都會直接使用。登入失敗（帳密錯誤、驗證碼一直失敗）則不會儲存。

> ⚠️ 記憶的密碼以**明文**存在 `config.toml`。此檔已列在 `.gitignore`，不會被 commit；
> 但請勿分享此檔，共用電腦上建議改用環境變數。要更換帳號，直接編輯或刪除 `config.toml` 的 `[account]` 即可。
日期不可早於今天。輸入日期後會查詢伺服器的可預約範圍（`ReservingStart` ~ `ReservingEnd`，新科為今天 ~ 今天+3），
若已開放就不等 06:00，確認後立即嘗試預約；查詢失敗時則照常詢問執行時機。

重試、排程等其他參數仍沿用 `config.toml`（沒有則用預設值）。

> 互動模式需要終端機輸入。工作排程器等非互動環境請使用 `python main.py book`。

### 非互動模式（讀取 `config.toml`）

```bat
REM 安裝套件、建立 config.toml
python main.py setup

REM 等到 config 的 run_at（預設 06:00）自動執行
python main.py book

REM 立即執行（不等待）
python main.py book --now

REM 立即執行但不真的送單（測試登入、預檢、規劃邏輯）
python main.py book --now --dry-run

REM 指定日期 / 設定檔
python main.py book --date 2026-12-10 --config D:\booking\config.toml

REM 列出某場館某項目的場地代碼
python main.py courts TMHK Badminton

REM 說明
python main.py --help
python main.py book --help
```

共用選項：`--log-file PATH`（預設專案目錄下 `booking.log`，傳 `""` 停用）、`-v`（除錯訊息）。
`config.toml` 與 `booking.log` 預設都放在**專案目錄**，與執行時所在目錄無關。

`book` 模式下，若有明確指定日期（`--date` 或 `target.date`）且該日期已在可預約範圍內，同樣會立即執行，不等 `run_at`。
（以 `days_ahead` 推算的日期是 06:00 才開放，行為不變。）

結束碼：`0` 全部成功、`2` 只訂到部分時段、`1` 失敗。

### 搭配 Windows 工作排程器

程式會自己等到 `run_at`，因此排程設定在開放前幾分鐘啟動即可：

1. 開啟「工作排程器」→「建立基本工作」
2. 觸發程序：每天 **05:50**
3. 動作：啟動程式
   - 程式或指令碼：`C:\path\to\teamweb-booker\.venv\Scripts\python.exe`
   - 新增引數：`C:\path\to\teamweb-booker\main.py book`（必須加 `book`，否則會進入互動模式）
4. 電腦需開機且不能睡眠（可在工作內容勾選「喚醒電腦以執行此工作」）

> 建議先校正 Windows 時間（設定 → 時間與語言 → 立即同步），本機時鐘誤差會直接影響搶位時機。

---

## 設定檔說明（`config.toml`）

| 區段 | 欄位 | 預設 | 說明 |
|---|---|---|---|
| `account` | `username` / `password` | — | 登入帳號（Email 或參賽編號）與密碼 |
| `target` | `location_id` | — | 場館代碼，例如 `TMHK` |
| | `courts` | — | 場地代碼清單，依優先順序 |
| | `start_times` | — | 偏好的開始時間清單，依優先順序 |
| | `duration_hours` | `2` | 連續預約時數 |
| | `days_ahead` | `3` | 目標日期 = 執行日 + N 天 |
| | `date` | 無 | 固定目標日期（覆蓋 `days_ahead`） |
| | `allow_split_courts` | `true` | 無單一場地可滿足時，允許跨場地 |
| | `fallback_to_any_time` | `false` | 偏好時段都失敗時，改試當天其他空檔 |
| | `court_count` | `1` | 同一時段要訂幾面場 |
| `schedule` | `run_at` | `06:00` | 開始送單時間（台北時間） |
| | `login_lead_seconds` | `60` | 登入準備提前秒數的基礎值，另加 `random(0, login_jitter_max_seconds)` |
| | `login_jitter_max_seconds` | `20` | 登入準備額外提前的隨機秒數上限，每次排程抽取一次；`0` 表示固定提前 |
| | `prefetch_lead_seconds` | `20` | 提前幾秒取得送單 token |
| `retry` | `max_retries` | `3` | 第一次之後的重試次數 |
| | `interval_seconds` | `1.0` | 重試基本間隔 |
| | `jitter_min_seconds` / `jitter_max_seconds` | `0.2` / `0.8` | 重試的隨機延遲範圍 |
| `request` | `delay_min_seconds` / `delay_max_seconds` | `0.1` / `0.5` | HTTP 請求前的隨機等待；排程到點後的首個請求省略 |
| | `min_interval_seconds` | `1.1` | 相鄰請求起點的最短間隔；回應時間計入此間隔 |
| | `rate_limit_max_retries` | `3` | 每個 HTTP 請求遇限流後的重試次數；`0` 表示不在 HTTP 層重試 |
| | `backoff_initial_seconds` / `backoff_max_seconds` | `4.0` / `30.0` | 限流後指數退避的初始值與上限；初始值須大於 0 且不超過上限 |
| `login` | `max_attempts` | `6` | 驗證碼辨識／登入最多嘗試次數 |
| | `retry_delay_seconds` | `8.0` | 登入重試間隔（網站會限制頻率） |

預設 06:00 預約時，會在 **05:58:40～05:59:00** 開始登入準備（包含取得驗證碼與登入），05:59:40 取得送單 token。
若啟動時已過登入準備時間，就立即開始準備；`--now` 或已開放日期的立即預約不等待、不抽取這段隨機提前量。
已有設定檔若仍設 `login_lead_seconds = 120`，請改成 `60`，才會採用提前 60～80 秒的時機。

### 每次嘗試的流程

以 `start_times = ["20:00"]`、`duration_hours = 2`、`courts = [C, D, B, A]` 為例：

1. （等待共用限速）查詢 C 場 → 若 20:00 與 21:00 都可訂，立即預約（預檢 + 送單），**不再查 D/B/A**
2. 否則（等待共用限速）查詢 D 場 → 同上判斷；依序再查 B、A
3. 若某場第一個時段送單失敗（被搶走），繼續查下一個場地
4. 四場都沒有同場連續時段 → 用已查到的資料嘗試**跨場地**組合，例如 C 20:00 + D 21:00（換場次數少、場地順序前面的優先）
5. （`fallback_to_any_time = true` 時）再嘗試當天其他開始時間
6. 若只訂到其中一個時段，先用已知資料、優先在已訂場地補齊缺口；不足時才再查尚未查詢的場地

`start_times` 有多個時，每查詢一個場地，會依序檢查每個偏好時段。

`court_count` > 1 時：第一面場依上述流程決定時段後，其餘每面場都必須是**同一時段**，同樣依「逐一查詢、同場優先、再跨場、補缺口」處理，且不會重複使用已訂到的時段。只訂到部分面數時結果為 `PARTIAL`。

每次嘗試失敗後，等待 `interval_seconds + random(jitter_min, jitter_max)` 秒重試，最多重試 `max_retries` 次。
所有 HTTP 請求（包含場館清單、驗證碼、登入、取 token、查詢、預檢、送單）都由同一 client 管理間隔。
送出前同時滿足「從本次呼叫起算的隨機等待」、「距上次請求起點至少 `min_interval_seconds`」及「限流冷卻結束」，取三者最晚時間，不重複累加等待。
例如上個請求已耗時 2 秒，就不再額外等待 1.1 秒，只需隨機等待。
排程到點後的首個請求不加入隨機等待，但仍遵守最小請求間隔與限流冷卻；後續請求及重試恢復一般等待。
間隔與冷卻使用單調時鐘，不受系統校時影響。

遇到 HTTP 429，或失敗 JSON 回應含 `請登入以獲得更佳體驗` 時，重送同一請求，預設等待 4、8、16 秒，最多重試 3 次。
調高重試次數時，指數退避最多 30 秒；`Retry-After` 支援秒數與 HTTP 日期，伺服器要求更久時優先遵守，不受 30 秒上限限制。
重試用盡會拋出限流錯誤，後續請求仍須等冷卻結束，再沿用既有登入／預約流程的錯誤處理及重試上限。
一般預約拒絕、HTTP 5xx、非 JSON 回應及網路逾時不會在 HTTP 層自動重送，沿用原本流程處理。

限速狀態由單一 client 共用；多個程式同時執行或同 IP 的其他流量不在此協調範圍內。舊設定檔不需新增欄位，會自動使用上述預設值。

---

## 網站分析紀錄

以下為 2026-12-07 以 curl 分析網站所得，網站改版時可能失效。

### 系統架構

- `teamweb.sporetrofit.com` 是「禔姆 Web App」（PHP），與台北市運動中心系統 `booking-tpsc.sporetrofit.com`（ASP.NET）是**不同系統**
- 已知場館代碼（`LID`）：

| LID | 名稱 | LID | 名稱 |
|---|---|---|---|
| `YHSC` | 永華國民運動中心 | `TMEGS` | 鼓山運動中心 |
| `TNSP` | 臺南市立游泳池 | `TMENZ` | 楠仔坑運動中心 |
| `TMHK` | 新科國民運動中心 | `TMAQG` | 前港公園游泳池 |
| `TMCY` | 嘉義國民運動中心 | `TMQNX` | 南新國小游泳池 |
| `TMOXS` | 香山綜合休閒運動館 | `TMBLH` | 龍亨健身俱樂部 |
| `TMOZD` | 竹東全民運動館 | `TMPYL` | 雲林縣國民運動中心 |
| `TMQSS` | 水上全民運動館 | | |

- 新科（`TMHK`）羽球場：`HKBadmintonA`～`HKBadmintonD`（羽球場A～D），一般時段 200 元/時，尖峰 450 元/時
- 新科的可預約範圍為「今天 ~ 今天+3 天」，每天 06:00 開放新的一天

### 預約流程與 API

| 步驟 | Request | 說明 |
|---|---|---|
| 1. 場地列表 | `POST /Location/LocationSubList/ajax/createTable/` | 參數 `LID`、`CategoryID`，回傳 HTML，內含 `LSID` / `LSIDName` |
| 2. 查可訂時段 | `POST /api/getRequestData.php` `serviceName=getResLocationAvailableData` | 參數 `LID`、`LSID`、`QueryDate`。**不需登入**，但需帶 `Origin`/`Referer`，否則回 `Invalid request origin`。`allowBooking=Y` 為可訂 |
| 3. 驗證碼 | `GET /login/` → `GET /login/ajax/captcha.php` | PNG 130x40，4 碼英數，存於 PHP session |
| 4. 登入 | `POST /login/ajax/login.php` | `email_account`、`password`、`verification_code`、`type=password`，回 `{"success":bool,"msg":...}` |
| 5. 取送單 token | `POST /Location/LocationSubList/LocationSub/Reserve/confirm.php` | 頁面中含 `csrfToken` 與 `formStartTime` |
| 6. 預檢 | `serviceName=checkAllowBooking` | `LID`、`LSID`、`useDate`、`startTime`、`endTime`；需登入，未登入回 `Unauthorized`。`ResultData.Result == "Y"` 為允許 |
| 7. 送單 | `serviceName=reserveLocation` | 上述欄位 + `members=""`、`LUID=""`、`formStartTime`、`website=""`、`csrfToken`。成功回 `ResultData.LUID`；失敗可能放在 `Dialog.Title/Message` 或 `ResultData.ResultMsg` |
| 8. 付款 | `pay.php` | `IsSupportPayment=Y` 時前端導向付款頁，**本程式不處理付款，訂到後請自行至 App/網站付款** |

### 防機器人機制

| 機制 | 說明 | 本程式處理方式 |
|---|---|---|
| 圖形驗證碼 | 伺服器端驗證，錯誤回 `驗證碼錯誤` | ddddocr 模型自動辨識；原 ddddocr 引擎曾以間隔 8 秒連續 4 次通過，新推論引擎仍需真實登入驗證 |
| Origin / Referer 檢查 | 缺少時回 `Invalid request origin` | 每個請求帶上 |
| `csrfToken` | 綁定 PHP session，同一 session 內固定不變 | 登入後取得一次，重複使用 |
| `formStartTime` | confirm 頁產生時的伺服器時間（毫秒） | 開放前 20 秒取得，送單時至少已過 3 秒 |
| `website` 蜜罐欄位 | 必須為空 | 固定送空字串 |
| 送出按鈕延遲 | 勾選同意後 2.5 秒才能按 | 同上，`formStartTime` 至少早於送單 3 秒 |
| **頻率限制** | 見下節 | 共用 1.1 秒最小起點間隔、限流辨識、指數退避及 `Retry-After` |

### 頻率限制（實測）

超過頻率時，API 回傳 `Status=0`、訊息 **`請登入以獲得更佳體驗`**（不是字面上的「請登入」意思）。

| 測試 | 結果 |
|---|---|
| 同一 session 連續快速請求 | 前 2 次成功，之後被擋 |
| 每次換新 session 連續快速請求 | 一樣前 2 次成功後被擋 → **以 IP 計算** |
| 請求起點間隔 0.9 秒 | 前 2 次後持續被擋 |
| 請求起點間隔 1.0 秒 | 時好時壞 |
| 請求起點間隔 1.1 秒 | 12 次全部成功 |
| 被擋後停止請求 | 約 3.5 秒恢復 |
| `login.php` | 同樣受限（快速重試登入會回此訊息） |

結論：**未登入狀態下，每個 IP 約每秒 1 次請求、可短暫連發 2 次**。登入後是否放寬尚未驗證（訊息暗示登入使用者可能較寬鬆）。

影響：若 06:00 先逐一查 4 個場地再預約 2 個時段（每個時段預檢 + 送單），共約 8 個請求，在此限制下需約 9 秒。

### 跨場地篩選 API（實測）

`createTable` 帶篩選參數可一次查出「指定時段有空的場地」：

```
POST /Location/LocationSubList/ajax/createTable/
LID=TMHK&CategoryID=Badminton&redirectFromFilter=true
&startDate=2026-12-10&endDate=2026-12-10&startTime=19:00&endTime=21:00
```

- 會**忽略 `LID`，回傳所有場館**符合條件的場地（需自行過濾 `LSID`）
- 19:00-21:00 已被訂滿的新科場地有被正確排除
- 每次約 1.2 秒（伺服器內部逐一查詢）
- 連續 5 次背對背請求皆成功，**看起來不受上述頻率限制**
- 未確認語意是「整段時間都有空」還是「時間內任一時段有空」

---

## 待辦 / 已知限制

- [x] 逐一查詢場地、查到即訂，減少 06:00 的請求數
- [x] 請求前加入隨機間隔（100～500ms）；排程到點後的首個請求省略
- [x] 統一 HTTP 限速與限流退避：預設起點間隔至少 1.1 秒，限流後指數退避並遵守 `Retry-After`；可用 `request` 設定調整
- [ ] `checkAllowBooking` 是否可省略（可減少一半請求數），需以真實帳號驗證
- [ ] 登入後的頻率限制是否放寬，需以真實帳號驗證
- [ ] 登入、送單流程尚未以真實帳號端到端驗證
- 不處理付款；訂到後請在期限內至 App / 網站付款
- 只訂到部分時段且重試用盡時，會回報 `PARTIAL`，請自行決定取消或保留

---

## 開發

在 Windows 上可使用 `python -m pip install -r requirements-build.txt` 及 `python scripts/build_windows.py` 建置免安裝版。
產物為 `dist/teamweb-booker-windows-x64.zip`；`python scripts/check_windows_bundle.py` 會測試解壓後的 EXE。

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # Windows: .venv\Scripts\pip
.venv/bin/pytest -q
```

完整 OCR 測試需先執行 `python main.py setup` 下載模型；未準備模型時只跳過實際模型辨識測試，其餘測試照常執行。
GitHub Actions 在 Windows、Linux 的 Python 3.12 與 3.15 執行安裝、模型準備及測試。
模型與字元表的授權及來源見 `third_party/ddddocr/`。

### 專案結構

```
main.py         # 唯一的 CLI 入口
teamweb_booker/
  cli.py        # 互動模式 / 子命令 setup、book、courts（第三方套件延遲載入，setup 前也能執行）
  interactive.py # 互動問答：場館、種類、日期、時間、時段數、場地數
  opening.py    # 判斷日期是否已在伺服器的可預約範圍內
  credential_store.py # 登入成功後將帳密寫入 config.toml 的 [account]
  config.py     # TOML 設定讀取與驗證
  models.py     # Slot、BookingOutcome 等資料模型
  planner.py    # 純邏輯：由可訂時段產生依優先順序排列的方案
  client.py     # 網站 HTTP API 封裝
  captcha.py    # ONNX ReferenceEvaluator 驗證碼辨識
  ocr_model.py  # 固定版本模型的下載、SHA-256 驗證與本機快取
  ocr_charset.json # 模型的英數字元索引
  scheduler.py  # 台北時區時鐘、等待、重試延遲
  booker.py     # 主流程：登入 → 取 token → 準時送單 → 重試 / 補缺口
tests/          # pytest（HTTP 以 responses 模擬，時間以 FakeClock 模擬）
```
