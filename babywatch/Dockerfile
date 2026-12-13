FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 curl ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# In-cot detection models (OpenCV Model Zoo: YOLOX-S Apache-2.0, YuNet MIT); hashes verified against tampering
WORKDIR /app/models
RUN curl -fsSL -o yolox_s.onnx https://github.com/opencv/opencv_zoo/raw/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx \
    && curl -fsSL -o yunet.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
    && echo "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063  yolox_s.onnx" | sha256sum -c - \
    && echo "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  yunet.onnx" | sha256sum -c -
# Large confirmation model (Megvii YOLOX-X, Apache-2.0): recognises baby even swaddled, side-on or in warm
# light; ~1 s per frame,
# only used to decide "baby has left the cot" (measured 12-09: baby in cot median 0.74, empty cot all ≤ 0.01)
RUN curl -fsSL -o yolox_x.onnx https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_x.onnx \
    && echo "c892d7aaf1c4746d8a4d675bec669a4db4f434b4ee1efb654bc9b353379c7c55  yolox_x.onnx" | sha256sum -c -

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Optional babycry component: cry confirmation and cause hints (needs only numpy/scipy). Source dir comes from
# additional_contexts in docker-compose.yml (BABYCRY_SRC in .env); default is the empty placeholder
# no-babycry/, in which case nothing is installed and
# babywatch logs crying episodes from Frigate's detection only
COPY --from=babycry . /tmp/babycry
RUN if [ -f /tmp/babycry/pyproject.toml ]; then pip install --no-cache-dir /tmp/babycry; \
    else echo "babycry 未提供：只用 Frigate 的哭声检测"; fi && rm -rf /tmp/babycry
COPY detector.py presence.py diaper.py ptz.py cry.py app.py ./
COPY tools ./tools

ENV PYTHONUNBUFFERED=1
CMD ["python", "app.py"]
