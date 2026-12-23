# 本地 GitHub Token 配置

Token 用于身份认证和提高 API 配额，不负责解决网络不通。代理配置与运行步骤见根目录 README.md。

## 生成你自己的 Token

登录 GitHub 后，在 Settings → Developer settings → Personal access tokens 中创建 Token，并设置适当的有效期。只读公共仓库时，classic Token 不需要勾选额外 scope；public_repo 并不是只读权限，本项目无需因此授予公共仓库写权限。参考 [GitHub scope 说明](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)。

不要复用截图或群聊中已经公开的 Token；此类 Token 应由持有人撤销并重新生成。

## 保存到本地

在项目根目录执行：

```powershell
Copy-Item .env.example .env
```

用编辑器打开 `.env`，在 `GITHUB_TOKEN=` 后填入新 Token。不要修改 `.env.example` 填入真实值。也可在自己的终端设置 GITHUB_TOKEN 或 GH_TOKEN 环境变量，环境变量优先于本地文件。脚本按当前目录、项目根目录依次查找 `.env`。

## 验证

```powershell
python src/collection/collect_data.py --check-network
```

`已加载 GitHub Token` 仅代表读取到了配置；随后返回 HTTP 200 才证明本次 API 请求成功。HTTP 401 表示认证失败。连接失败或超时应检查网络与代理，不能通过更换 Token 解决。

## 提交前

`.gitignore` 已忽略 `.env`，但手动压缩整个目录不会自动遵守 .gitignore。请使用提供的提交包或只打包明确允许的源码和模板。不要把 Token 写入代码、截图、说明文档或聊天记录，也不要将本地 `.env` 打包。
