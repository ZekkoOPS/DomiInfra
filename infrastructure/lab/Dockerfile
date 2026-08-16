FROM alpine:3.22

RUN apk add --no-cache openssh-server ca-certificates \
    && adduser -D -h /home/domiinfra -s /bin/sh domiinfra \
    && passwd -d domiinfra \
    && mkdir -p /home/domiinfra/.ssh /var/log/domiinfra-lab /run/sshd \
    && chown -R domiinfra:domiinfra /home/domiinfra \
    && chmod 700 /home/domiinfra/.ssh

COPY entrypoint.sh /usr/local/bin/lab-entrypoint
COPY service-control.sh /usr/local/bin/domiinfra-lab-service

RUN chmod 755 /usr/local/bin/lab-entrypoint /usr/local/bin/domiinfra-lab-service

EXPOSE 2222
ENTRYPOINT ["/usr/local/bin/lab-entrypoint"]
