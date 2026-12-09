FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATABASE_PATH=/state/speakflow.db
WORKDIR /app
COPY requirements.lock .
RUN --mount=type=secret,id=build_ca if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi && pip install --no-cache-dir -r requirements.lock
RUN groupadd --gid 16001 speakflow && useradd --uid 16001 --gid 16001 --no-create-home speakflow && mkdir -p /state && chown speakflow:speakflow /state
COPY --chmod=u=rwX,go=rX server ./server
COPY --chmod=u=rwX,go=rX web ./web
COPY --chmod=u=rwX,go=rX prompts ./prompts
COPY --chmod=u=rwX,go=rX data ./data
COPY --chmod=u=rwX,go=rX scripts ./scripts
USER speakflow
EXPOSE 3000
HEALTHCHECK --interval=20s --timeout=4s --start-period=8s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:3000/healthz',timeout=2)"
CMD ["uvicorn","server.main:app","--host","0.0.0.0","--port","3000","--workers","1","--no-access-log"]
