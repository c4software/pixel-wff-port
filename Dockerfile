# Outils Java isolés : jadx (décompilation) et validateur WFF officiel de Google.
FROM alpine:3 AS dl
ADD https://github.com/skylot/jadx/releases/download/v1.5.6/jadx-1.5.6.zip /j.zip
RUN mkdir /jadx && unzip -q /j.zip -d /jadx
FROM eclipse-temurin:21-jre
COPY --from=dl /jadx /opt/jadx
ADD --chmod=644 https://github.com/google/watchface/releases/download/latest/wff-validator.jar /opt/wff-validator.jar
