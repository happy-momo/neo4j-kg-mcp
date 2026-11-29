FROM python:3.10-slim

WORKDIR /app

# 系统依赖（curl 用于健康检查）
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 先安装依赖（利用 Docker 缓存）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 创建非 root 用户
RUN groupadd -r mcpuser && useradd -r -g mcpuser mcpuser

# 复制代码
COPY --chown=mcpuser:mcpuser . .

RUN mkdir -p .data/jobs && chown -R mcpuser:mcpuser /app

USER mcpuser

ENV PYTHONUNBUFFERED=1

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8765/mcp || exit 1

# Streamable HTTP 模式（Agent 平台对接）
CMD ["python", "-m", "kg_mcp.server", "--http", "--host", "0.0.0.0", "--port", "8765"]
