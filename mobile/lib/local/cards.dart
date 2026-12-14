import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/painting.dart';

/// Draws backgrounds and on-screen text as PNG pictures with Flutter's own text engine, so Arabic is
/// joined and right-to-left exactly as in the app. FFmpeg then only lays the pictures over the video.
class CardPainter {
  static Color parse(String hex) {
    final h = hex.replaceFirst('#', '');
    return Color(int.parse(h.length == 6 ? 'FF$h' : h, radix: 16));
  }

  static bool isRtl(String text) => RegExp(r'[֐-ࣿיִ-﷿ﹰ-﻿]').hasMatch(text);

  static Future<void> _write(ui.Picture pic, int w, int h, String path) async {
    final img = await pic.toImage(w, h);
    final data = await img.toByteData(format: ui.ImageByteFormat.png);
    img.dispose();
    await File(path).writeAsBytes(data!.buffer.asUint8List(), flush: true);
  }

  /// A gradient background with two soft circles, for scenes that have no picture of their own.
  static Future<void> background(String path, int w, int h, Color a, Color b, int seed) async {
    final rec = ui.PictureRecorder();
    final c = Canvas(rec);
    final rect = Rect.fromLTWH(0, 0, w.toDouble(), h.toDouble());
    final flip = seed.isOdd;
    c.drawRect(rect, Paint()..shader = ui.Gradient.linear(
        flip ? rect.topRight : rect.topLeft, flip ? rect.bottomLeft : rect.bottomRight, [a, b]));
    final s = w < h ? w : h;
    c.drawCircle(Offset(w * (flip ? 0.2 : 0.8), h * 0.25), s * 0.35,
        Paint()..color = const Color(0x14FFFFFF));
    c.drawCircle(Offset(w * (flip ? 0.85 : 0.15), h * 0.8), s * 0.25,
        Paint()..color = const Color(0x10FFFFFF));
    await _write(rec.endRecording(), w, h, path);
  }

  /// A transparent layer with the scene's on-screen text (title, lower third, call to action) and the
  /// spoken line as a subtitle at the bottom. Returns false when there is nothing to draw.
  static Future<bool> overlay(String path, int w, int h,
      {String text = '', String style = 'none', String subtitle = '', Color textColor = const Color(0xFFFFFFFF),
      Color accent = const Color(0xFFF59E0B)}) async {
    if ((text.trim().isEmpty || style == 'none') && subtitle.trim().isEmpty) return false;
    final rec = ui.PictureRecorder();
    final c = Canvas(rec);
    final s = (w < h ? w : h).toDouble();
    const shadow = [Shadow(color: Color(0xAA000000), blurRadius: 12, offset: Offset(0, 3))];

    TextPainter painter(String t, double size, FontWeight weight, Color color, double maxW,
        {List<Shadow>? shadows}) {
      final tp = TextPainter(
        text: TextSpan(text: t, style: TextStyle(fontSize: size, fontWeight: weight, color: color, height: 1.25,
            shadows: shadows)),
        textAlign: TextAlign.center,
        textDirection: isRtl(t) ? TextDirection.rtl : TextDirection.ltr,
        maxLines: 4,
        ellipsis: '…',
      )..layout(maxWidth: maxW);
      return tp;
    }

    if (text.trim().isNotEmpty && style != 'none') {
      switch (style) {
        case 'lower_third':
          final tp = painter(text, s * 0.055, FontWeight.w600, textColor, w * 0.8);
          final pad = s * 0.025;
          final box = Rect.fromLTWH((w - tp.width) / 2 - pad, h * 0.62 - pad, tp.width + pad * 2, tp.height + pad * 2);
          c.drawRRect(RRect.fromRectAndRadius(box, Radius.circular(pad)), Paint()..color = accent.withValues(alpha: 0.92));
          tp.paint(c, Offset((w - tp.width) / 2, h * 0.62));
        case 'cta':
          final tp = painter(text, s * 0.07, FontWeight.w800, textColor, w * 0.82);
          final pad = s * 0.035;
          final top = (h - tp.height) / 2;
          final box = Rect.fromLTWH((w - tp.width) / 2 - pad, top - pad, tp.width + pad * 2, tp.height + pad * 2);
          c.drawRRect(RRect.fromRectAndRadius(box, Radius.circular(pad)), Paint()..color = accent);
          tp.paint(c, Offset((w - tp.width) / 2, top));
        default: // title, kinetic
          final tp = painter(text, s * 0.085, FontWeight.w800, textColor, w * 0.86, shadows: shadow);
          tp.paint(c, Offset((w - tp.width) / 2, (h - tp.height) / 2 - (subtitle.isEmpty ? 0 : s * 0.05)));
      }
    }
    if (subtitle.trim().isNotEmpty) {
      final tp = painter(subtitle, s * 0.042, FontWeight.w500, const Color(0xFFFFFFFF), w * 0.88);
      final pad = s * 0.018;
      final top = h - tp.height - h * 0.07;
      final box = Rect.fromLTWH((w - tp.width) / 2 - pad, top - pad, tp.width + pad * 2, tp.height + pad * 2);
      c.drawRRect(RRect.fromRectAndRadius(box, Radius.circular(pad)), Paint()..color = const Color(0xB3000000));
      tp.paint(c, Offset((w - tp.width) / 2, top));
    }
    await _write(rec.endRecording(), w, h, path);
    return true;
  }
}
