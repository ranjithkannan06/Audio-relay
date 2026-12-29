#include "../../Dashboard/MixerServer.hpp"
#include <QCoreApplication>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkProxy>

int main(int argc, char** argv) {
    QCoreApplication app(argc, argv);
    int calls = 0;
    MixerServer server(&app, [&](QJsonObject cmd) {
        ++calls;
        return QJsonObject{{"status", "ok"}, {"value", cmd.value("value")}};
    });
    auto url = server.start();
    if (url.host() != "127.0.0.1" || url.fragment().isEmpty()) return 1;
    QNetworkAccessManager client;
    client.setProxy(QNetworkProxy::NoProxy);
    auto request = [&](bool api, bool auth) {
        QNetworkRequest req(url.resolved(QUrl(api ? "/api" : "/")));
        req.setRawHeader("Content-Type", "application/json");
        req.setRawHeader("Origin", url.adjusted(QUrl::RemovePath | QUrl::RemoveFragment).toEncoded());
        if (auth) req.setRawHeader("X-Mixer", url.fragment().toUtf8());
        auto* reply = api ? client.post(req, QByteArrayLiteral("{\"value\":42}")) : client.get(req);
        QEventLoop loop;
        QObject::connect(reply, &QNetworkReply::finished, &loop, &QEventLoop::quit);
        loop.exec();
        auto body = reply->readAll();
        reply->deleteLater();
        return body;
    };
    if (!request(false, false).contains("Bluetooth mixer")) return 2;
    if (!request(true, false).isEmpty() || calls != 0) return 3;
    auto data = QJsonDocument::fromJson(request(true, true)).object();
    return calls == 1 && data.value("value").toInt() == 42 ? 0 : 4;
}
