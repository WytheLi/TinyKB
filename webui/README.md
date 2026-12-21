# TinyKB WebUI

TinyKB WebUI 是 TinyKB 的单页前端，使用 Vue 3、TypeScript、Vite 和 Ant Design Vue 构建。Vue Router 管理页面与访问权限，Pinia 管理登录状态。

## 快速启动

使用 Node.js 和 npm。[package.json](./package.json) 要求 Node.js 版本满足 `^20.19.0 || >=22.12.0`。在仓库根目录执行以下命令。

```bash
cd webui
npm ci
npm run dev
```

`npm run build` 执行类型检查并生成 `dist`，部署时由 Nginx 反向代理/静态托管提供访问。
