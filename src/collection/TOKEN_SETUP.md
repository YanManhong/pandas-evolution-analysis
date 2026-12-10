# GitHub Personal Access Token 配置步骤

> 本文档写给本项目的每位成员：照着做即可完成 Token 的申请与本地配置。
> 用途：GitHub REST API 认证。未认证时每小时只能请求 60 次，认证后每小时 5000 次，
> 采集 pandas 四年数据必须用 Token。

---

## 0. 先弄清楚：Token 是什么

GitHub Personal Access Token（个人访问令牌，简称 PAT）是一串类似密码的字符串，
用来证明"是你在调用 GitHub API"。它跟你的 GitHub 登录密码作用类似，但：

- 只授权你勾选的**范围**（我们只需要 `public_repo` 公共仓库读取权限）；
- 可以随时在网页上**撤销**（revoke）；
- 只能在你**自己电脑**上用，绝不能提交到仓库、发给别人、截图发群里。

一句话：**Token 是密码，别外传。**

---

## 1. 申请 Token（每个成员各申请一个）

1. 打开浏览器，登录你的 GitHub 账号：<https://github.com>
2. 点击右上角你的**头像** → **Settings**（设置）
3. 页面左下角找到并点击 **Developer settings**（开发者设置）
4. 点击左侧 **Personal access tokens** → **Tokens (classic)**
5. 点击右侧 **Generate new token** → 选 **Generate new token (classic)**
6. 填表：
   - **Note**（备注）：随便填，例如 `pandas-analysis`，方便以后认出它
   - **Expiration**（有效期）：建议选 **90 days**（过期后重新申请即可）
   - **Select scopes**（勾选权限）：**只需勾选 `public_repo`** 一项即可
     （我们的研究对象是公开仓库，只读访问，不需要别的权限）
7. 拉到页面最下方，点击 **Generate token**
8. 页面会显示一串以 `ghp_` 开头的字符串（**只会显示这一次**），
   点右侧复制按钮把它复制下来，先存到一个临时地方（如记事本）。

> 注意：关掉页面后就再也看不到这串 Token 了，只能重新生成。

---

## 2. 把 Token 配置到本地（二选一）

推荐方式 **A**（写进 `.env` 文件），最省事、队友通用。

### 方式 A：写进项目根目录的 `.env` 文件（推荐）

1. 进入项目根目录 `pandas-evolution-analysis`
2. 把里面的 `.env.example` 复制一份，改名为 `.env`：

   Windows PowerShell：
   ```powershell
   Copy-Item .env.example .env
   ```

3. 用记事本（或任意编辑器）打开 `.env`，把 `GITHUB_TOKEN=` 后面填上你的 Token：
   ```
   GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxx
   ```
   （保存时保持纯文本，前后不要有多余空格）

4. 完成。代码会自动读取这个文件，**且 `.env` 已被 `.gitignore` 忽略，不会进 Git。**

### 方式 B：临时设置环境变量（仅当前终端窗口生效）

- **Windows PowerShell**：
  ```powershell
  $env:GITHUB_TOKEN = "ghp_xxxxxxxxxxxxxxxxxxxx"
  ```
- **Windows CMD**：
  ```cmd
  set GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxx
  ```
- **macOS / Linux（bash / zsh）**：
  ```bash
  export GITHUB_TOKEN="ghp_xxxxxxxxxxxxxxxxxxxx"
  ```

> 此方式只在**当前这个终端窗口**里有效，关掉窗口就失效，适合临时使用。

---

## 3. 验证是否配置成功

在项目根目录执行下面命令（连不上 GitHub 会超时，属网络问题，不是 Token 问题）：

```powershell
python src/collection/collect_data.py --collect repo
```

观察输出：

- 出现 **"已加载 GitHub Token（认证访问...）"** → 配置成功；
- 出现 **"未检测到 Token（未认证访问...）"** → Token 没读到，回到第 2 步检查；
- 接着能打印出仓库的创建时间 / stars / forks → 说明能正常访问 API。

---

## 4. 安全红线（务必遵守）

- ❌ 不要把 Token 写进 `collect_data.py`、`.env.example` 等任何会提交的文件；
- ❌ 不要把 `.env` 提交到 Git（它已被 `.gitignore` 忽略，提交前先 `git status` 确认）；
- ❌ 不要发群里、不要截图、不要写进论文正文；
- ✅ Token 泄露或到期时，去 GitHub 的 Personal access tokens 页面点 **Delete / Regenerate** 即可作废重来。

---

## 常见问题

**Q：我没看到 `ghp_` 开头，而是 `github_pat_` 开头？**
那说明你生成的是 **Fine-grained token**。也可以，但生成时要选对仓库
`pandas-dev/pandas` 并勾选只读权限，稍麻烦。建议直接按第 1 步选
**Tokens (classic)** 更省事。

**Q：Token 过期了怎么办？**
回到 GitHub → Settings → Developer settings → Personal access tokens，
删掉旧的，按第 1 步重新生成一个，再更新 `.env` 里的值即可。

**Q：`git status` 里出现 `.env` 怎么办？**
如果它被 Git 跟踪了（本仓库不会，因为已忽略），执行
`git rm --cached .env` 把它移出跟踪，并确认 `.gitignore` 里有 `.env` 这一行。
