package ru.onigiri.remo32;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Person;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;
import android.os.IBinder;
import android.webkit.CookieManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Джарвис звонит через приложение.
 *
 * Google FCM здесь нет и не будет: он тянет Play Services, аккаунт разработчика и чужой сервер
 * посредине. Вместо этого служба сама раз в несколько секунд спрашивает компьютер через Tailscale,
 * не звонит ли Джарвис. Ответ крошечный, батарею это почти не ест; а когда телефон не спрашивал
 * дольше двух минут, демон звонить в приложение не пытается и сразу звонит по сотовому.
 *
 * Постоянное уведомление обязательно: без него Android (и особенно Samsung) убивает службу.
 */
public class RingService extends Service {
    static final String ACTION_ANSWER = "ru.onigiri.remo32.ANSWER";
    static final String ACTION_DECLINE = "ru.onigiri.remo32.DECLINE";
    static final String EXTRA_TEXT = "ring_text";
    private static final String CH_WAIT = "wait";
    private static final String CH_RING = "ring";
    private static final int ID_WAIT = 1;
    private static final int ID_RING = 2;

    private volatile boolean running = true;
    private volatile String ringId;
    private volatile String ringPc;
    private volatile String ringText;

    static void start(Context context) {
        Intent intent = new Intent(context, RingService.class);
        if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent);
        else context.startService(intent);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel wait = new NotificationChannel(CH_WAIT, "Джарвис на связи",
                NotificationManager.IMPORTANCE_MIN);
        wait.setShowBadge(false);
        nm.createNotificationChannel(wait);
        NotificationChannel ring = new NotificationChannel(CH_RING, "Звонки Джарвиса",
                NotificationManager.IMPORTANCE_HIGH);
        ring.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        ring.enableVibration(true);
        ring.setVibrationPattern(new long[]{0, 800, 600, 800, 600});
        ring.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(ring);

        Notification n = new Notification.Builder(this, CH_WAIT)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentTitle("Джарвис может позвонить")
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(ID_WAIT, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING);
        } else {
            startForeground(ID_WAIT, n);
        }
        new Thread(this::loop, "ring-poll").start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_ANSWER.equals(action) || ACTION_DECLINE.equals(action)) {
            final boolean answer = ACTION_ANSWER.equals(action);
            final String id = ringId, pc = ringPc, text = ringText;
            stopRinging();
            if (answer) {
                Intent open = new Intent(this, MainActivity.class)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        .putExtra(EXTRA_TEXT, text == null ? "" : text);
                startActivity(open);
            }
            if (id != null) {
                new Thread(() -> {
                    try {
                        post(pc, answer ? "answered" : "declined", id);
                    } catch (Exception ignored) {
                        // Ответ не дошёл — демон сочтёт звонок пропущенным и позвонит ещё раз.
                    }
                }).start();
            }
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void loop() {
        while (running) {
            try {
                poll();
            } catch (Exception ignored) {
                // Нет сети или Tailscale выключен — просто спросим позже.
            }
            try {
                Thread.sleep(ringId != null ? 2000 : 8000);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void poll() throws Exception {
        JSONArray pcs = request("GET", base() + "api/pcs", null).getJSONArray("data");
        for (int i = 0; i < pcs.length(); i++) {
            JSONObject pc = pcs.getJSONObject(i);
            if (!"online".equals(pc.optString("state"))) continue;
            JSONObject ring = post(pc.getString("id"), "poll", "").optJSONObject("ring");
            if (ring != null) {
                if (!ring.getString("id").equals(ringId)) {
                    ringPc = pc.getString("id");
                    ringText = ring.optString("text");
                    ringId = ring.getString("id");
                    showRing();
                }
                return;
            }
        }
        // Звонок кончился без ответа: демон уже решает, звонить ли снова.
        if (ringId != null) stopRinging();
    }

    private void showRing() {
        PendingIntent answer = action(ACTION_ANSWER, 1);
        PendingIntent decline = action(ACTION_DECLINE, 2);
        PendingIntent full = PendingIntent.getActivity(this, 3,
                new Intent(this, IncomingActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder b = new Notification.Builder(this, CH_RING)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentTitle("Джарвис звонит")
                .setCategory(Notification.CATEGORY_CALL)
                .setFullScreenIntent(full, true)
                .setOngoing(true)
                .setVisibility(Notification.VISIBILITY_PUBLIC);
        if (Build.VERSION.SDK_INT >= 31) {
            b.setStyle(Notification.CallStyle.forIncomingCall(
                    new Person.Builder().setName("Джарвис").setImportant(true).build(), decline, answer));
        } else {
            b.addAction(new Notification.Action.Builder(null, "Сбросить", decline).build());
            b.addAction(new Notification.Action.Builder(null, "Ответить", answer).build());
        }
        Notification n = b.build();
        // Звонит, пока не ответят или не сбросят, а не один раз, как обычное уведомление.
        n.flags |= Notification.FLAG_INSISTENT;
        getSystemService(NotificationManager.class).notify(ID_RING, n);
    }

    private void stopRinging() {
        ringId = null;
        getSystemService(NotificationManager.class).cancel(ID_RING);
        sendBroadcast(new Intent(IncomingActivity.ACTION_GONE).setPackage(getPackageName()));
    }

    private PendingIntent action(String name, int code) {
        return PendingIntent.getService(this, code, new Intent(this, RingService.class).setAction(name),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private String base() {
        String url = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                .getString(MainActivity.KEY_URL, MainActivity.DEFAULT_URL);
        return url.endsWith("/") ? url : url + "/";
    }

    private JSONObject post(String pc, String action, String id) throws Exception {
        JSONObject body = new JSONObject().put("action", action).put("id", id);
        JSONObject got = request("POST", base() + "api/pcs/" + pc + "/justday/ring", body.toString());
        JSONObject data = got.optJSONObject("data");
        return data == null ? new JSONObject() : data;
    }

    /** Запрос к контроллеру с тем же печеньем сессии, что у WebView: входить второй раз не нужно. */
    private static JSONObject request(String method, String url, String body) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(5000);
        c.setReadTimeout(10000);
        c.setRequestMethod(method);
        String cookie = CookieManager.getInstance().getCookie(url);
        if (cookie != null) c.setRequestProperty("Cookie", cookie);
        if (body != null) {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream out = c.getOutputStream()) {
                out.write(body.getBytes(StandardCharsets.UTF_8));
            }
        }
        try (InputStream in = c.getResponseCode() < 400 ? c.getInputStream() : c.getErrorStream()) {
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            byte[] chunk = new byte[4096];
            for (int n; in != null && (n = in.read(chunk)) > 0; ) buf.write(chunk, 0, n);
            return new JSONObject(buf.toString("UTF-8"));
        } finally {
            c.disconnect();
        }
    }
}
