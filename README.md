# TinyKB

TinyKB 基于 langchain 的开源企业级智能体项目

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

### 4. 启动开发服务

```bash
uv run python manage.py runserver 127.0.0.1:8000 --settings=settings.development --noreload
```

### 5. 模型变更和独立管理命令

首次建库可直接执行 `migrate` 或运行启动脚本。`migrate --plan` 只预览待执行的操作，不会建表。修改模型后再用 `makemigrations` 生成迁移文件，核对后随代码提交。

```bash
uv run python manage.py makemigrations --settings=settings.development
# 可选，预览迁移计划
uv run python manage.py migrate --plan --settings=settings.development
# 实际应用迁移，创建或更新数据库表
uv run python manage.py migrate --noinput --settings=settings.development
# 收集静态文件
uv run python manage.py collectstatic --noinput --settings=settings.development
```

### 6. 运行回归测试

```bash
uv run python manage.py test --settings=settings.testing
uv run python manage.py spectacular --validate --fail-on-warn --settings=settings.testing --file schema.yaml
cd webui
npx playwright install chromium
npm test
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
