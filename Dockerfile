# One image recipe for all four Python services. SERVICE is the service's folder.
FROM python:3.11-slim
ARG SERVICE
ENV PYTHONPATH=/srv PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY ${SERVICE}/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /srv
COPY libs libs
COPY security security
COPY services services
COPY ${SERVICE} ${SERVICE}
WORKDIR /srv/${SERVICE}
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
