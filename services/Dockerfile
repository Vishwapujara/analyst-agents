# The image every Phase 4 function runs (one image, a different handler per function).
# Built for arm64 (Graviton) by infra/scripts/build_push.sh.
FROM public.ecr.aws/lambda/python:3.13

# Dependencies first, so code changes don't reinstall them
COPY requirements.lock.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.lock.txt

# Only the code the pipeline needs: no data, no .env, no tests, no evals
COPY agents ${LAMBDA_TASK_ROOT}/agents
COPY rules ${LAMBDA_TASK_ROOT}/rules
COPY config ${LAMBDA_TASK_ROOT}/config
COPY prompts ${LAMBDA_TASK_ROOT}/prompts
COPY mcp_servers ${LAMBDA_TASK_ROOT}/mcp_servers
COPY observability ${LAMBDA_TASK_ROOT}/observability
COPY services ${LAMBDA_TASK_ROOT}/services
COPY evals ${LAMBDA_TASK_ROOT}/evals
COPY data/__init__.py data/paths.py data/dictionary.py data/dictionary.yaml ${LAMBDA_TASK_ROOT}/data/

ARG RELEASE=unknown
ENV RELEASE=${RELEASE}
# The handler is chosen per function (Terraform image_config); this is the default
CMD ["services.api.handler.handler"]
