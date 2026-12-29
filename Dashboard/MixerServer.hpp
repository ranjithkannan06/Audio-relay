#pragma once
#include <QDesktopServices>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMap>
#include <QVariant>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>
#include <QUrl>
#include <QUuid>
#include <functional>

// Local, single-request HTTP connections. All control operations run on
// the GUI thread, never on the audio callback thread.
class MixerServer : public QTcpServer {
    QByteArray token = QUuid::createUuid().toByteArray(QUuid::WithoutBraces);
    std::function<QJsonObject(QJsonObject)> apply;
    QByteArray host() const { return "127.0.0.1:" + QByteArray::number(serverPort()); }

    static void reply(QTcpSocket* client, const QByteArray& body = {}, bool html = false) {
        client->setProperty("done", true);
        QByteArray response = body.isEmpty() ? "HTTP/1.1 400 Bad Request\r\n" : "HTTP/1.1 200 OK\r\n";
        response += "Connection: close\r\nCache-Control: no-store\r\n"
                    "Content-Security-Policy: default-src 'none'; img-src data:; script-src 'unsafe-inline'; "
                    "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'\r\nContent-Type: ";
        response += html ? "text/html; charset=utf-8" : "application/json";
        client->write(response + "\r\nContent-Length: " + QByteArray::number(body.size()) + "\r\n\r\n" + body);
        client->disconnectFromHost();
    }

    void receive(QTcpSocket* client) {
        if (client->property("done").toBool()) return;
        const auto bytes = client->peek(16384);
        if (bytes.size() >= 16384) return reply(client);
        int end = bytes.indexOf("\r\n\r\n");
        if (end < 0) return;
        auto lines = bytes.left(end).split('\n');
        auto route = lines.takeFirst().trimmed();
        QMap<QByteArray, QByteArray> headers;
        for (const auto& line : lines) {
            int pos = line.indexOf(':');
            auto key = line.left(pos).trimmed().toLower();
            if (pos <= 0 || headers.contains(key)) return reply(client);
            headers[key] = line.mid(pos + 1).trimmed();
        }
        if (headers["host"] != host() || headers.contains("transfer-encoding")) return reply(client);
        if (route == "GET / HTTP/1.1") {
            QFile page(":/index.html");
            if (!page.open(QIODevice::ReadOnly)) return reply(client);
            return reply(client, page.readAll(), true);
        }
        bool ok = false;
        int length = headers["content-length"].toInt(&ok);
        if (route != "POST /api HTTP/1.1" || headers["origin"] != "http://" + host() ||
            headers["x-mixer"] != token || headers["content-type"] != "application/json" ||
            !ok || length < 2 || length > 4096) return reply(client);
        if (bytes.size() < end + 4 + length) return;
        auto doc = QJsonDocument::fromJson(bytes.mid(end + 4, length));
        if (!doc.isObject()) return reply(client);
        auto result = apply(doc.object());
        if (result.isEmpty()) return reply(client);
        reply(client, QJsonDocument(result).toJson(QJsonDocument::Compact));
    }

public:
    MixerServer(QObject* owner, std::function<QJsonObject(QJsonObject)> callback)
        : QTcpServer(owner), apply(std::move(callback)) {
        connect(this, &QTcpServer::newConnection, this, [this] {
            while (auto* client = nextPendingConnection()) {
                connect(client, &QTcpSocket::disconnected, client, &QObject::deleteLater);
                if (findChildren<QTcpSocket*>().size() > 16) { client->abort(); continue; }
                client->setReadBufferSize(16384);
                QTimer::singleShot(5000, client, [client] { client->abort(); });
                connect(client, &QTcpSocket::readyRead, this, [this, client] { receive(client); });
                if (client->bytesAvailable()) receive(client);
            }
        });
    }

    QUrl start() {
        if (!isListening() && !listen(QHostAddress::LocalHost, 0)) return {};
        return QUrl::fromEncoded("http://" + host() + "/#" + token);
    }

    bool openDashboard() {
        const auto url = start();
        return url.isValid() && QDesktopServices::openUrl(url);
    }
};
