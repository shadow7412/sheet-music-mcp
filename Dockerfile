FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/shadow7412/sheet-music-mcp"
RUN apt-get update && apt-get install -y --no-install-recommends lilypond=2.24.1-2 fonts-dejavu-core fonts-liberation2 ghostscript \
    && rm -rf /var/lib/apt/lists/*
COPY build/patch_musicxml2ly.py /tmp/patch_musicxml2ly.py
RUN python /tmp/patch_musicxml2ly.py /usr/bin/musicxml2ly /usr/bin/musicxml2ly \
    && rm /tmp/patch_musicxml2ly.py
COPY build/install_profondo.py build/profondo.sha256 /tmp/
RUN python /tmp/install_profondo.py /usr/share/lilypond/2.24.1/fonts /usr/share/doc/sheet-music-mcp/profondo \
    && rm /tmp/install_profondo.py /tmp/profondo.sha256
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 score && useradd --uid 10001 --gid score --no-create-home score
COPY server.py .
COPY ui ./ui
COPY tests ./tests
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp XDG_CACHE_HOME=/tmp/cache MPLCONFIGDIR=/tmp/mpl
USER 10001:10001
EXPOSE 8000
CMD ["python", "server.py"]
