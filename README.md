# TinyKB

TinyKB 是基于 langchain 的开源企业级智能体项目

## 本地运行

### 1. 安装项目依赖

```bash
uv sync --locked --python 3.12
```

### 2. 配置本地环境变量

```bash
if [ ! -e .env ]; then
    cp .env.example .env
fi
```

### 3. 检查配置并初始化数据库

`manage.py` 默认使用 `settings.production`。本地运行时显式指定 `settings.development`，下文所有 Django 管理命令都使用这一配置。

```bash
uv run python manage.py check --settings=settings.development
uv run python manage.py migrate --settings=settings.development
```

### 4. 启动开发服务

```bash
uv run python manage.py runserver 127.0.0.1:8000 --settings=settings.development
```


## pre-commit 代码检查

项目通过 [pre-commit](https://pre-commit.com/) 运行格式化与静态检查。工具在各自的隔离环境中安装，无需额外将 Black、isort、Flake8 加入项目运行依赖。

### 安装提交前钩子

每次新克隆仓库后执行一次：

```bash
uv run pre-commit install --hook-type pre-commit
```

### 手动运行检查

验证钩子配置：

```bash
uv run pre-commit validate-config
```

检查所有 Git 已跟踪的文件：

```bash
uv run pre-commit run --all-files --show-diff-on-failure
```

只检查当前暂存的文件：

```bash
uv run pre-commit run
```
