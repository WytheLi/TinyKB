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

### 3. 启动开发服务

```bash
uv run python manage.py migrate --settings=settings.development
uv run python manage.py init_model_providers --settings=settings.development
# 首次使用且尚无管理员时创建管理员账户
uv run python manage.py createsuperuser --settings=settings.development
uv run python manage.py runserver 127.0.0.1:8000 --settings=settings.development --noreload
```

数据库迁移只创建供应商目录表。首次部署或增加供应商时，手动运行 [init_model_providers 管理命令](apps/setting/management/commands/init_model_providers.py)，默认保留已有启用状态和排序。

### 4. 每 30 分钟同步供应商模型目录

| 接入状态 | 供应商 |
| --- | --- |
| 已接入云服务 | Azure OpenAI、百度千帆 |
| 规划中的云服务 | DeepSeek、通义千问 Qwen、GLM、月之暗面（Kimi）、Anthropic、OpenAI |
| 规划中的本地部署 | Ollama、vLLM |

**使用 uv 直接启动 Celery**

```bash
# 终端一
DJANGO_SETTINGS_MODULE=settings.development uv run celery -A tinykb worker --pool=solo --loglevel=INFO

# 终端二
DJANGO_SETTINGS_MODULE=settings.development uv run celery -A tinykb beat --loglevel=INFO
```

生产环境使用 `settings.production` 完成建表和手动初始化，随后分别运行 `bash bin/start.sh worker` 和 `bash bin/start.sh beat`。两个脚本分支默认加载生产配置。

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
npm ci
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
