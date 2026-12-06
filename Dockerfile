# Stage 1: Build frontend
FROM node:20-slim AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

# Stage 2: Python backend
FROM python:3.12-slim
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc curl && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend code
COPY backend/ ./backend/
COPY third_party/ ./third_party/
COPY pyproject.toml .
COPY ai_config.json .
COPY stock_list.json .
# DM-122：favorites.json 已归档至 data/archive/favorites.json.deprecated
# （自选已全面迁移到 SQLite favorites 表）。原 `COPY favorites.json .` 依赖一个
# 遗留文件，该文件一旦被清理即导致 docker build 失败，故移除。

# Copy built frontend
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist/

# Create data directory with proper permissions
RUN mkdir -p /app/data && chmod 777 /app/data

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/api/health || exit 1

# Run
CMD ["python", "-m", "backend"]
