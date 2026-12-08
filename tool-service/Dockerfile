FROM python:3.11-slim

WORKDIR /app

# Service dependencies, the libraries generated tools may import, and ruff (static checks).
COPY requirements.txt sandbox_requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir -r sandbox_requirements.txt \
    && pip install --no-cache-dir ruff

# Unprivileged user the sandbox demotes candidate code to.
RUN useradd -m sandboxuser

COPY . .
RUN mkdir -p dynamic_tools db documents && chown -R sandboxuser:sandboxuser dynamic_tools db documents

EXPOSE 9000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "9000"]
