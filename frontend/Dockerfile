# 컨테이너에서 사용할 백엔드 주소를 빌드 시점의 요청 전달 설정에 반영한다.
FROM node:24-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ARG BACKEND_API_ORIGIN=http://backend:8000
ENV BACKEND_API_ORIGIN=$BACKEND_API_ORIGIN
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
ENV NEXT_STANDALONE=1
COPY . .
RUN npm run build

FROM node:24-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
