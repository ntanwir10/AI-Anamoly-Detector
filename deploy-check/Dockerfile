FROM python:3.13-alpine
ENV PYTHONUNBUFFERED=1
COPY anomaly_check.py /anomaly_check.py
USER 65534
ENTRYPOINT ["python3", "/anomaly_check.py"]
