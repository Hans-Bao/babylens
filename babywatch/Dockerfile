FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 curl ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# 在床检测模型（OpenCV Model Zoo：YOLOX-S Apache-2.0，YuNet MIT），校验哈希防止下载被篡改
WORKDIR /app/models
RUN curl -fsSL -o yolox_s.onnx https://github.com/opencv/opencv_zoo/raw/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx \
    && curl -fsSL -o yunet.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
    && echo "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063  yolox_s.onnx" | sha256sum -c - \
    && echo "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  yunet.onnx" | sha256sum -c -
# 确认用的大模型（Megvii YOLOX-X，Apache-2.0）：裹着包被、侧脸、暖光下也认得出宝宝，每帧约 1 秒，
# 只在要判定"宝宝离开了婴儿床"时用（12-09 实测：床里宝宝中位 0.74，空床全部 ≤ 0.01）
RUN curl -fsSL -o yolox_x.onnx https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_x.onnx \
    && echo "c892d7aaf1c4746d8a4d675bec669a4db4f434b4ee1efb654bc9b353379c7c55  yolox_x.onnx" | sha256sum -c -

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# 哭声确认与原因（github.com/Hans-Bao/babycry，只依赖 numpy/scipy）。
# 源码来自 docker-compose.yml 里的 additional_contexts（默认是和本项目并列的 ../babycry）
COPY --from=babycry . /tmp/babycry
RUN pip install --no-cache-dir /tmp/babycry && rm -rf /tmp/babycry
COPY detector.py presence.py diaper.py ptz.py cry.py app.py ./
COPY tools ./tools

ENV PYTHONUNBUFFERED=1
CMD ["python", "app.py"]
