
GitHub: https://github.com/workeveryday114/-
# GitHub 发布状态

本目录的插件源码可直接作为仓库：

```text
plugin/stimulus-control/
```

当前环境没有 GitHub 仓库 URL，也没有可用的 GitHub token；提供的 `__Host-user_session` / `user_session_same_site` 是 DSH 的会话 cookie，不是 GitHub 凭据，不能用来 push。

需要发布时，请提供：

- GitHub 仓库 URL（或 `owner/repo`）；
- GitHub PAT（只给 `repo` 权限）；
- 目标分支。

不要把 GitHub PAT 写进源码或包。

## 本机 DSH 端口冲突

Profile 的 `cordis.patch.yml` 把 webserver 固定到 3080；`--port 3081` 不覆盖它。用这个 overlay：

```bash
dsh web --patch /path/to/p9submit/dsh-port-3081.yml
```

或在 `~/.dsh/profiles/web/cordis.patch.yml` 把 `port: 3080` 改为 `3081`。
