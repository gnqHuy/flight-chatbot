# Image frontend Next.js — bản build production (thay "npm run dev" của bản cũ).
# Build từ docker-compose.yml ở gốc repo:  docker compose --profile app build frontend
#
# NEXT_PUBLIC_API_URL được NHÚNG vào code JS lúc build và chạy trong TRÌNH DUYỆT của người dùng → phải là địa chỉ
# trình duyệt gọi được (http://localhost:8000/...), KHÔNG phải tên service trong mạng compose (http://backend:8000).
# Đổi địa chỉ backend = build lại image.
# Dùng node bản Debian (slim), không dùng alpine: package-lock.json tạo trên Windows, gói native (swc, tailwind,
# lightningcss) bản glibc ít rủi ro thiếu hơn bản musl.

FROM node:24-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:24-slim AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_OUTPUT_STANDALONE=1 \
    NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:24-slim AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
EXPOSE 3000
CMD ["node", "server.js"]
