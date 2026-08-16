FROM alpine:3.22
RUN apk add --no-cache ca-certificates curl jq openssl
COPY enroll.sh /usr/local/bin/enroll
RUN chmod 0555 /usr/local/bin/enroll
ENTRYPOINT ["/usr/local/bin/enroll"]
