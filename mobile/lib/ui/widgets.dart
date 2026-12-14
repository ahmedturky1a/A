import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_state.dart';

String errorText(BuildContext context, Object e) {
  if (e is ApiException) {
    return e.isNetwork ? context.tr('error_network') : e.message;
  }
  return context.tr('error_generic', {'m': e});
}

void toast(BuildContext context, String text) =>
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));

/// Loads data with [load] and rebuilds on refresh; shows a spinner, an error with Try again, or [builder].
class AsyncView<T> extends StatefulWidget {
  const AsyncView({super.key, required this.load, required this.builder, this.pollEvery});

  final Future<T> Function() load;
  final Widget Function(BuildContext context, T data, Future<void> Function() reload) builder;
  final Duration? pollEvery;

  @override
  State<AsyncView<T>> createState() => _AsyncViewState<T>();
}

class _AsyncViewState<T> extends State<AsyncView<T>> {
  T? _data;
  Object? _error;
  bool _loading = true;
  bool _disposed = false;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }

  Future<void> _reload() async {
    try {
      final d = await widget.load();
      if (_disposed) return;
      setState(() {
        _data = d;
        _error = null;
        _loading = false;
      });
    } catch (e) {
      if (_disposed) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
    final every = widget.pollEvery;
    if (every != null && !_disposed) {
      Future.delayed(every, () {
        if (!_disposed && mounted && (ModalRoute.of(context)?.isCurrent ?? true)) _reload();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _data == null) return const Center(child: CircularProgressIndicator());
    if (_error != null && _data == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text(errorText(context, _error!), textAlign: TextAlign.center),
            const SizedBox(height: 12),
            FilledButton(
                onPressed: () {
                  setState(() => _loading = true);
                  _reload();
                },
                child: Text(context.tr('retry'))),
          ]),
        ),
      );
    }
    return RefreshIndicator(onRefresh: _reload, child: widget.builder(context, _data as T, _reload));
  }
}

class StatTile extends StatelessWidget {
  const StatTile({super.key, required this.label, required this.value, this.icon});

  final String label;
  final String value;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        child: Row(children: [
          if (icon != null) ...[Icon(icon, color: cs.primary), const SizedBox(width: 10)],
          Expanded(
            child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
              // long numbers shrink to fit instead of spilling out of the card
              FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: AlignmentDirectional.centerStart,
                  child: Text(value, style: tt.titleLarge, maxLines: 1)),
              Text(label, style: tt.bodySmall, maxLines: 1, overflow: TextOverflow.ellipsis),
            ]),
          ),
        ]),
      ),
    );
  }
}

/// Two columns of [StatTile]s whose height follows the text size, so nothing overflows on a small phone.
class StatGrid extends StatelessWidget {
  const StatGrid({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final scale = MediaQuery.textScalerOf(context).scale(1);
    return GridView(
      shrinkWrap: true,
      physics: const NeverScrollableScrollPhysics(),
      padding: const EdgeInsets.all(12),
      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: 2, mainAxisExtent: 28 + 52 * scale, crossAxisSpacing: 4, mainAxisSpacing: 4),
      children: children,
    );
  }
}

class StatusChip extends StatelessWidget {
  const StatusChip(this.status, {super.key, this.prefix = 'job_status_'});

  final String status;
  final String prefix;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final color = switch (status) {
      'succeeded' || 'completed' => Colors.green,
      'failed' || 'dead_letter' => cs.error,
      'running' || 'producing' => cs.primary,
      _ => cs.outline,
    };
    final key = '$prefix$status';
    final label = context.tr(key);
    return Chip(
      label: Text(label == key ? status : label),
      side: BorderSide(color: color),
      labelStyle: TextStyle(color: color),
      visualDensity: VisualDensity.compact,
    );
  }
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 20, 16, 8),
        child: Text(text, style: Theme.of(context).textTheme.titleMedium),
      );
}

/// The app's mark (see tool/make_logo.py).
class AppLogo extends StatelessWidget {
  const AppLogo({super.key, this.size = 88});

  final double size;

  @override
  Widget build(BuildContext context) => Image.asset('assets/branding/logo.png',
      width: size, height: size, filterQuality: FilterQuality.medium, semanticLabel: context.tr('app_name'));
}
