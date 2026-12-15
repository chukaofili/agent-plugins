# The Agent Plugins copy lives in its own folder because kagent reads a root
# plugin.json first, which would switch its Claude harness off the Claude format.
FROM alpine:3.24 AS agent-plugin
RUN apk add --no-cache jq
COPY .claude-plugin/plugin.json /claude.json
RUN jq '{"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"} + .' /claude.json > /plugin.json

FROM scratch
COPY . /
COPY --from=agent-plugin /plugin.json /agent-plugin/plugin.json
COPY skills /agent-plugin/skills
