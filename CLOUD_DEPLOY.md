# 智序 SmartSchedule — 0 元免费云端部署指南

部署完成后，**电脑彻底关机也能用**：
- 手机无论连 Wi-Fi 还是 5G，直接打开专属 HTTPS 网址（可添加到手机桌面变全屏 App）；
- 电脑开机打开同一个网址，数据实时同步；
- 每天北京时间 **09:00 / 12:00 / 18:00** 自动向你的 ntfy / 微信 / 企业微信 / 邮箱推送重点提醒。

全套使用 **GitHub + Supabase + Render** 免费额度，**全程 0 元、无需绑卡**。

---

## 第 1 步：把项目上传到你的 GitHub（私有仓库）
> 已内置 `.gitignore`，你本地的数据库和 API Key **绝对不会** 被上传，请放心。

1. 登录 [github.com](https://github.com) → 点击右上角 `+` → **New repository**。
2. 仓库名填 `smart-schedule`，可见性选 **Private（私有）**，点击创建。
3. 在本地项目文件夹打开终端，依次执行（把 `<你的用户名>` 换成你的 GitHub 用户名）：
   ```powershell
   git init
   git add .
   git commit -m "init smart schedule"
   git branch -M main
   git remote add origin https://github.com/<你的用户名>/smart-schedule.git
   git push -u origin main
   ```

---

## 第 2 步：创建免费云数据库（Supabase，500MB 永久免费）
1. 打开 [supabase.com](https://supabase.com) → 用 GitHub 登录 → 点 **New project**。
2. 填一个项目名（如 `smart-schedule`）、设置一个数据库密码（记住它，不要含特殊符号 `@` `#` `/`），Region 选离国内近的 **Singapore（新加坡）** 或 **Tokyo（东京）**，点创建。
3. 创建好后，点顶部 **Connect** → 选 **Session pooler**（支持 IPv4，Render 免费版最稳）→ 复制那条以 `postgresql://` 开头的连接字符串，把其中的 `[YOUR-PASSWORD]` 替换成你刚设的数据库密码。
   * 这串地址就是后面要填的 **`DATABASE_URL`**。

---

## 第 3 步：在 Render 免费部署后端与网页（0 元）
1. 打开 [render.com](https://render.com) → 用 GitHub 登录。
2. 点右上角 **New +** → 选 **Web Service** → 连接你刚才创建的 `smart-schedule` 仓库。
3. 基本配置（Render 会自动识别 `render.yaml`，也可手动核对）：
   * **Runtime**：`Python 3`
   * **Build Command**：`pip install -r requirements.txt`
   * **Start Command**：`uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   * **Instance Type**：选 **Free（\$0/month）**
4. 在下方 **Environment Variables（环境变量）** 添加 4 个变量：
   | Key | Value（示例） | 说明 |
   | :--- | :--- | :--- |
   | `TZ` | `Asia/Shanghai` | 北京时间，确保截止时间与早中晚提醒准确 |
   | `DATABASE_URL` | `postgresql://postgres.xxx:密码@aws-...` | 第 2 步复制的 Supabase 地址 |
   | `APP_PASSWORD` | `你自定义的密码` | 访问口令，防止陌生人打开你的网址（输一次记 30 天） |
   | `CRON_SECRET` | `随便编一串英文数字` | 定时提醒接口密钥，第 4 步会用到 |
5. 点击 **Deploy Web Service**，等待 2 分钟左右部署完成，顶部会出现你的专属永久 HTTPS 网址：
   * 例如：`https://smart-schedule-xxxx.onrender.com`
6. 打开这个网址 → 输入 `APP_PASSWORD` 解锁 → 点右上角 **⚙️ 设置**，重新填一下你的 DeepSeek API Key、ntfy 频道名、Server酱 SendKey、企业微信或邮箱即可！

---

## 第 4 步：开启每天 9 点 / 12 点 / 18 点自动推送（0 元）
因为 Render 免费版 15 分钟没人访问会自动休眠，我们用项目里已经写好的 GitHub Actions 定时唤醒并推送：

1. 打开你刚才建的 GitHub 仓库 → 点顶部 **Settings** → 左侧 **Secrets and variables** → **Actions**。
2. 点 **New repository secret**，添加 2 个 Secret：
   * `APP_URL`：填第 3 步获得的网址（末尾不要加 `/`，如 `https://smart-schedule-xxxx.onrender.com`）
   * `CRON_SECRET`：填你在 Render 里设的同一串 `CRON_SECRET`
3. 点仓库顶部的 **Actions** → 选 **Daily Smart Schedule Reminder** → 点 **Run workflow** 测试一次，手机立刻收到推送就大功告成了！

---

## 手机端体验升级
因为 Render 提供的是正式 **HTTPS** 网址，现在用安卓 **Edge / Chrome** 打开你的 `https://smart-schedule-xxxx.onrender.com`，点「添加到主屏幕」，就能得到一个**全屏无地址栏、无论 Wi-Fi 还是 5G、电脑关机也能 24 小时同步**的「智序」桌面 App！
