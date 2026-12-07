FROM python:3.12.11-slim

WORKDIR /app

RUN pip install --no-cache-dir PyYAML~=6.0.2 pydantic~=2.11.0

COPY rules_config.yml /app/rules_config.yml
COPY run_checks.py /app/run_checks.py

ENTRYPOINT ["python", "/app/run_checks.py"]
CMD ["/workspace"]
