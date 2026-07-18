import 'package:flutter/material.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

void main() {
  runApp(const MyApp());
}

class MyApp extends StatelessWidget {
  const MyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return const MaterialApp(
      home: HomePage(),
      debugShowCheckedModeBanner: false,
    );
  }
}

class HomePage extends StatefulWidget {
  const HomePage({super.key});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {

  String status = "Disconnected";

  void connect() {
    final channel = WebSocketChannel.connect(
      Uri.parse("ws://10.83.5.193:8765"),
    );

    setState(() {
      status = "Connected";
    });

    channel.stream.listen((message) {});
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text("SyncSpeaker"),
      ),
      body: Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [

            Text(
              status,
              style: const TextStyle(fontSize: 25),
            ),

            const SizedBox(height: 20),

            ElevatedButton(
              onPressed: connect,
              child: const Text("Connect"),
            ),

          ],
        ),
      ),
    );
  }
}