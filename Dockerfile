# Build the UI, then serve it and the API from one small Python image.
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
RUN cd backend && python -m workbench.build_db && rm data/online_retail.csv
COPY --from=ui /ui/dist frontend/dist
WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "workbench.api:app", "--host", "0.0.0.0", "--port", "8000"]
