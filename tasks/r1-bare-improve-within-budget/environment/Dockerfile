FROM zenml-bench/base:0.96.4
# research_bare/ is synced from shared/projects/research_bare by scripts/sync_project.sh; do not edit it here.
COPY research_bare /app/research_bare
WORKDIR /app/research_bare
RUN chown -R agent:agent /app /home/agent && chmod 700 /var/lib/zenml-bench
