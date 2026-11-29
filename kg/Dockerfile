# kg: one static-ish binary on a small Debian image. Built from the repository root's kg/ folder:
#   docker build -t kg:0.1.0 kg
FROM rust:1.91-slim-bookworm AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
# dependencies first, so a code change does not rebuild them
RUN mkdir src && echo 'fn main() {}' > src/main.rs && touch src/lib.rs && cargo build --release --locked && rm -rf src
COPY src src
COPY web web
RUN touch src/main.rs src/lib.rs && cargo build --release --locked

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates wget && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home /data kg && mkdir -p /data && chown kg /data
COPY --from=build /src/target/release/kg /usr/local/bin/kg
USER kg
WORKDIR /data
ENV KG__SERVER__HOST=0.0.0.0 KG__BUILD__DB_PATH=/data/kg.db KG__ACTIVITY__DB_PATH=/data/activity.db
EXPOSE 8090
HEALTHCHECK --interval=10s --retries=5 CMD wget -q -O /dev/null http://127.0.0.1:8090/healthz || exit 1
ENTRYPOINT ["kg"]
CMD ["serve"]
