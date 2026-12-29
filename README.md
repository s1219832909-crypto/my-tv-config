# 创维 85G6D 私人静态配置仓（方案 B + 方案 C）

这是一个**零服务器、纯静态托管**的 FongMi / TVBox 配置仓库模板。推到 GitHub 并开启 Pages（或接入 Cloudflare Pages）后，电视直接订阅静态链接即可，平时用**手机浏览器/GitHub App**就能删改源，不需要开电脑。

## 目录说明

- `tv.json`：主力单仓配置（FongMi 直接填这个的 Pages 地址）
- `multi.json`：多仓目录配置（第一条指向你自己的 `tv.json`，后面挂公开备用仓）
- `jar/`：可选，存放稳定的开源 `spider.jar`
- `rules/xbpq/`：方案 C 梯度 1 —— 纯 JSON 网页提取规则模板
- `rules/js/`：方案 C 梯度 2 —— drpy2 JS 规则模板（需配合 `drpy2.min.js`）
- `scripts/check_config.py`：本地/CI 自动校验 JSON 语法、计算本地 `jar` 的 MD5、测活远程链接
- `.github/workflows/pages-and-check.yml`：每次提交自动校验并部署到 GitHub Pages，每天定时测活

## 3 分钟上线步骤

1. 在 GitHub 新建一个 **Public** 仓库（例如 `my-tv-config`）。
2. 把本目录 (`tv-config-repo`) 里的所有文件推送到该仓库的 `main` 分支。
3. 打开仓库 `Settings → Pages`：
   - Source 选择 **`GitHub Actions`**。
4. 等待约 30 秒部署完成，你的专属订阅地址就是：
   - 单仓（FongMi 推荐）：`https://你的用户名.github.io/my-tv-config/tv.json`
   - 多仓：`https://你的用户名.github.io/my-tv-config/multi.json`
5. *(强烈推荐更稳的国内访问)*：登录 [Cloudflare Pages](https://pages.cloudflare.com/) 绑定同一个 GitHub 仓库（构建命令留空、输出目录填 `.`），即可自动获得国内连通性更佳的静态站点，绑一个自己的域名更稳。

## 手机无电脑维护日常

1. 在手机打开 GitHub App / 网页版进入本仓库。
2. 编辑 `tv.json`（替换失效站点或新增你挑好的 4K 网盘/动漫站点）→ 点击 **Commit**。
3. 等约 30 秒自动发布完成后，在创维 85G6D 的 FongMi 里点一下**「重载/刷新」**即可生效。
