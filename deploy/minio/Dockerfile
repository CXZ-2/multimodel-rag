# 官方旧镜像已无法获取，从项目原来指定的固定版本源码构建。
FROM golang:1.20-alpine AS build
RUN apk add --no-cache ca-certificates curl
WORKDIR /src
RUN curl -fL --retry 3 https://codeload.github.com/minio/minio/tar.gz/refs/tags/RELEASE.2023-03-20T20-16-18Z | tar -xz --strip-components=1
ENV GOPROXY=https://goproxy.cn,direct
RUN CGO_ENABLED=0 go build -trimpath -o /minio .

FROM alpine:3.20
RUN apk add --no-cache ca-certificates
COPY --from=build /minio /usr/local/bin/minio
COPY --from=build /src/LICENSE /licenses/LICENSE
EXPOSE 9000 9001
ENTRYPOINT ["minio"]
