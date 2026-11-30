FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONUTF8=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    x11vnc \
    novnc \
    websockify \
    openbox \
    python3-tk \
    fonts-dejavu-core \
    xclip \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m pip install --no-cache-dir \
    numpy==2.4.6 \
    Pillow==12.3.0

RUN useradd --create-home --uid 1000 --shell /bin/sh preview \
    && mkdir -p /app /scratch /run/ppms-preview \
    && chown preview:preview /scratch /run/ppms-preview

COPY Other-files/preview/entrypoint.sh /usr/local/bin/preview-entrypoint.sh
RUN chmod 755 /usr/local/bin/preview-entrypoint.sh

USER preview
WORKDIR /app

EXPOSE 6080

ENTRYPOINT ["/usr/local/bin/preview-entrypoint.sh"]
