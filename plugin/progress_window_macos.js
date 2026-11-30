// Use system Cocoa rather than depending on wxPython in KiCad's isolated Python environment.
ObjC.import('Cocoa');
ObjC.bindFunction('kill', ['int', ['int', 'int']]);

function run(argv) {
  const [title, message, ownerText] = argv;
  const owner = Number(ownerText);
  if (!Number.isInteger(owner) || owner <= 0) throw new Error('Invalid action PID');

  const app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  const window = $.NSWindow.alloc.initWithContentRectStyleMaskBackingDefer(
    $.NSMakeRect(0, 0, 460, 150), $.NSWindowStyleMaskTitled, $.NSBackingStoreBuffered, false,
  );
  window.title = $(title);
  window.level = $.NSFloatingWindowLevel;
  window.releasedWhenClosed = false;

  function label(text, rect) {
    const field = $.NSTextField.alloc.initWithFrame(rect);
    field.stringValue = $(text);
    field.editable = false;
    field.selectable = false;
    field.bezeled = false;
    field.drawsBackground = false;
    window.contentView.addSubview(field);
    return field;
  }
  label(message, $.NSMakeRect(20, 88, 420, 44));
  const elapsed = label('処理中… 0 秒', $.NSMakeRect(20, 20, 420, 24));
  const bar = $.NSProgressIndicator.alloc.initWithFrame($.NSMakeRect(20, 64, 420, 16));
  bar.indeterminate = true;
  bar.usesThreadedAnimation = true;
  window.contentView.addSubview(bar);
  bar.startAnimation(null);
  window.center;
  window.makeKeyAndOrderFront(null);
  app.activateIgnoringOtherApps(true);

  const started = Date.now();
  // The action normally terminates this helper. Also close it if the action crashes.
  while ($.kill(owner, 0) === 0) {
    elapsed.stringValue = $(`処理中… ${Math.floor((Date.now() - started) / 1000)} 秒`);
    // Pump Cocoa events while waiting; the routing process remains completely independent.
    const until = $.NSDate.dateWithTimeIntervalSinceNow(0.1);
    const event = app.nextEventMatchingMaskUntilDateInModeDequeue(
      $.NSUIntegerMax, until, $.NSDefaultRunLoopMode, true,
    );
    if (event) app.sendEvent(event);
    app.updateWindows;
  }
  bar.stopAnimation(null);
  window.close;
}
