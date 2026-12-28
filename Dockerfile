FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=8080
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --create-home mcp \
    && chown mcp:mcp /app
COPY server.py cards.py data.py forward.py ./
USER mcp
EXPOSE 8080
CMD ["python", "server.py"]
