package ru.onigiri.remo32;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Оболочка вокруг веб-интерфейса JustDay.
 *
 * Приложение намеренно тонкое: вся логика живёт в контроллере на домашнем ПК,
 * и дублировать её здесь означало бы иметь две расходящиеся версии. Задача
 * оболочки — значок на экране, полный экран без адресной строки и адрес,
 * который не нужно набирать каждый раз.
 */
public class MainActivity extends Activity {

    /**
     * Адрес по умолчанию.
     *
     * В исходнике намеренно стоит заглушка: настоящий тайлнет-адрес — это
     * адрес конкретного дома, и в репозитории ему не место. Сборщик
     * подставляет сюда значение из REMO32_URL или из android/url.txt
     * (оба в git не идут). Если не подставить — приложение просто покажет
     * экран настройки и попросит ввести адрес руками.
     */
    static final String DEFAULT_URL = "http://remo32.example:8080/";

    static final String PREFS = "remo32";
    static final String KEY_URL = "url";

    private static final int ASK_MIC = 1;
    private static final int ASK_NOTIFY = 2;

    private WebView web;
    private FrameLayout root;
    private View errorView;
    private boolean updateChecked;
    private boolean retryAfterTailscale;

    /** Просьба страницы о микрофоне, отложенная до ответа системы. */
    private PermissionRequest micRequest;

    @Override
    @SuppressLint("SetJavaScriptEnabled")
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#000000"));
        setContentView(root);

        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        // Без этого не работает localStorage, а в нём живут избранные кнопки
        // и выбранная вкладка — без него приложение забывало бы настройки
        // при каждом запуске.
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        // Интерфейс сам задаёт масштаб через viewport; системное укрупнение
        // шрифта ломало бы сетку пульта.
        s.setTextZoom(100);
        // Вибрация. navigator.vibrate в WebView молчит, и приложение было мёртвым под
        // пальцем. Системный тактильный отклик, как у клавиатуры и переключателей:
        // короткий щелчок, а не жужжание мотора, и разрешения не требует.
        web.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public void tap(String kind) {
                boolean r = Build.VERSION.SDK_INT >= 30;  // CONFIRM и REJECT — с Android 11
                int k = r && "confirm".equals(kind) ? HapticFeedbackConstants.CONFIRM
                        : r && "reject".equals(kind) ? HapticFeedbackConstants.REJECT
                        : "tick".equals(kind) ? HapticFeedbackConstants.CLOCK_TICK
                        : HapticFeedbackConstants.KEYBOARD_TAP;
                web.post(() -> web.performHapticFeedback(k));
            }
        }, "Haptics");
        // Версия оболочки — в User-Agent. Страница по ней понимает, что она
        // внутри приложения, и может честно сказать «обнови приложение»
        // вместо «микрофон не разрешён», когда сборка старая и микрофон
        // странице отдать просто некому.
        s.setUserAgentString(s.getUserAgentString() + " JustDayApp/" + version());

        web.setBackgroundColor(Color.parseColor("#000000"));
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);

        // Микрофон странице сам по себе не достаётся: сначала разрешение у
        // системы, и только потом — у WebView. Спрашиваем ровно в тот момент,
        // когда человек нажал кнопку голоса, а не при запуске приложения.
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                boolean wantsMic = false;
                for (String resource : request.getResources()) {
                    if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resource)) {
                        wantsMic = true;
                    }
                }
                if (!wantsMic) {
                    // Камеру и всё остальное страница не просит — и не получит.
                    request.deny();
                    return;
                }
                if (Build.VERSION.SDK_INT < 23
                        || checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                           == PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                    return;
                }
                micRequest = request;
                requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            }

            @Override
            public void onPermissionRequestCanceled(PermissionRequest request) {
                micRequest = null;
            }
        });

        // Файл с компьютера — в «Загрузки» телефона.
        //
        // WebView сам ничего не скачивает: ссылка с download просто ничего не
        // делала, и «Сохранить» в приложении выглядело сломанным, работая в
        // браузере. Отдаём системному загрузчику — с уведомлением о ходе и
        // готовым файлом в «Загрузках», как у любого другого приложения.
        web.setDownloadListener(this::download);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // Своё открываем внутри. Чужое (ссылки из подсказок к плану: YouTube,
                // сайты) — в браузере или в приложении YouTube: внутри пульта у чужой
                // страницы нет ни «назад», ни входа в аккаунт.
                Uri to = request.getUrl();
                Uri home = Uri.parse(view.getUrl() == null ? "" : view.getUrl());
                if (to.getHost() == null || to.getHost().equals(home.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, to));
                } catch (ActivityNotFoundException e) {
                    return false;
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    showError(String.valueOf(error.getDescription()));
                }
            }

            @Override
            public void onPageFinished(WebView view, String loadedUrl) {
                // Проверяем обновление после загрузки страницы, а не до неё:
                // к этому моменту в CookieManager уже лежит сессия, а пульт
                // на экране — то есть проверка ничего не задерживает.
                // Один раз за запуск: спрашивать при каждом возврате на
                // вкладку значило бы дёргать сервер без повода.
                if (!updateChecked) {
                    updateChecked = true;
                    new Updater(MainActivity.this, url()).check(false);
                }
            }
        });

        updateScreenOnPolicy();

        if (Build.VERSION.SDK_INT >= 28) {
            getWindow().getAttributes().layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }

        web.loadUrl(url());
        offerPairing(getIntent());
        answerRing(getIntent());
        setupRinging();
    }

    /**
     * Чтобы Джарвис мог позвонить: служба, уведомления и разрешение не усыплять приложение.
     * Samsung без последнего убивает службу через несколько минут, и звонок не приходит.
     */
    private void setupRinging() {
        RingService.start(this);
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, ASK_NOTIFY);
            return;
        }
        android.os.PowerManager pm = getSystemService(android.os.PowerManager.class);
        if (!pm.isIgnoringBatteryOptimizations(getPackageName())) {
            @SuppressLint("BatteryLife")
            Intent ask = new Intent(android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName()));
            try { startActivity(ask); } catch (ActivityNotFoundException ignored) { }
            return;
        }
        android.app.NotificationManager nm = getSystemService(android.app.NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 34 && !nm.canUseFullScreenIntent()) {
            toast("Разреши JustDay показывать звонок на весь экран");
            try {
                startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT,
                        Uri.parse("package:" + getPackageName())));
            } catch (ActivityNotFoundException ignored) { }
        }
    }

    /** «Ответить» на звонок Джарвиса: открыть его экран и сказать вслух, зачем звонил. */
    private void answerRing(Intent intent) {
        final String text = intent == null ? null : intent.getStringExtra(RingService.EXTRA_TEXT);
        if (text == null) return;
        intent.removeExtra(RingService.EXTRA_TEXT);
        String base = url();
        web.loadUrl(base + (base.endsWith("/") ? "" : "/") + "#/jarvis");
        if (text.isEmpty()) return;
        final android.speech.tts.TextToSpeech[] tts = new android.speech.tts.TextToSpeech[1];
        tts[0] = new android.speech.tts.TextToSpeech(this, status -> {
            if (status != android.speech.tts.TextToSpeech.SUCCESS) return;
            tts[0].setLanguage(new java.util.Locale("ru", "RU"));
            tts[0].speak(text, android.speech.tts.TextToSpeech.QUEUE_FLUSH, null, "ring");
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        offerPairing(intent);
        answerRing(intent);
    }

    /**
     * Сопряжение по QR: `justday phone pair` на компьютере показывает ссылку
     * remo32://pair?url=…, камера телефона открывает по ней приложение, и
     * адрес не надо набирать руками. Меняется он только после «Подключиться»:
     * иначе любая страница со ссылкой remo32:// могла бы молча увести
     * приложение на чужой сервер с поддельной формой входа.
     */
    private void offerPairing(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"remo32".equals(data.getScheme()) || !"pair".equals(data.getHost())) return;
        intent.setData(null);  // при возврате из недавних не спрашивать второй раз
        final String value = data.getQueryParameter("url");
        if (value == null || !(value.startsWith("https://") || value.startsWith("http://"))) {
            toast("В коде нет адреса компьютера");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Подключиться к компьютеру?")
                .setMessage(value)
                .setPositiveButton("Подключиться", (dialog, which) -> {
                    getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, value).apply();
                    hideError();
                    web.loadUrl(url());
                })
                .setNegativeButton("Отмена", null)
                .show();
    }

    @Override
    public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        updateScreenOnPolicy();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (retryAfterTailscale && web != null) {
            // Tailscale does not expose an external switch API: the owner enables its VPN in that app
            // and confirms Android's system prompt. Returning here retries the saved private URL.
            retryAfterTailscale = false;
            hideError();
            web.reload();
        }
    }

    /** Keep the display awake only for the sideways Stream Deck, not normal browsing. */
    private void updateScreenOnPolicy() {
        boolean streamDeck = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE
                && getResources().getConfiguration().screenHeightDp <= 500;
        if (streamDeck) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    /**
     * Скачать то, на что нажали в интерфейсе.
     *
     * Печенье сессии добавляем руками: системный загрузчик — отдельный от
     * WebView процесс, своих печений у него нет, и без этого контроллер
     * ответил бы ему «требуется вход», а в «Загрузках» оказалась бы страница
     * входа вместо фотографии.
     */
    private void download(String url, String userAgent, String disposition,
                          String mimeType, long length) {
        try {
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null) request.addRequestHeader("Cookie", cookie);
            request.addRequestHeader("User-Agent", userAgent);
            String name = URLUtil.guessFileName(url, disposition, mimeType);
            request.setTitle(name);
            request.setMimeType(mimeType);
            request.setNotificationVisibility(
                    DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            // Именно в общие «Загрузки», а не в папку приложения: файл нужен
            // галерее и «поделиться», а не самому приложению.
            request.setDestinationInExternalPublicDir(
                    Environment.DIRECTORY_DOWNLOADS, name);
            DownloadManager manager = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            if (manager == null) throw new IllegalStateException("нет службы загрузок");
            manager.enqueue(request);
            toast("Сохраняется: " + name);
        } catch (RuntimeException error) {
            toast("Не удалось сохранить: " + error.getMessage());
        }
    }

    private void toast(final String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        if (code == ASK_NOTIFY) {
            setupRinging();
            return;
        }
        if (code != ASK_MIC) {
            super.onRequestPermissionsResult(code, permissions, results);
            return;
        }
        PermissionRequest request = micRequest;
        micRequest = null;
        if (request == null) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            request.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
        } else {
            // Отказ — тоже ответ: страница покажет свою подсказку, а не
            // останется ждать разрешения, которого не будет.
            request.deny();
        }
    }

    private String version() {
        try {
            String name = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            return name == null ? "0" : name;
        } catch (PackageManager.NameNotFoundException e) {
            return "0";
        }
    }

    private String url() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        return prefs.getString(KEY_URL, DEFAULT_URL);
    }

    /**
     * Экран «не достучались». Показывает адрес и даёт его исправить: без
     * этого при переезде сети приложение осталось бы навсегда сломанным,
     * и починить его было бы можно только пересборкой.
     */
    private void showError(String message) {
        if (errorView != null) return;

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(Color.parseColor("#000000"));
        int pad = (int) (24 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("Не удалось открыть JustDay");
        title.setTextColor(Color.parseColor("#E6E9EF"));
        title.setTextSize(18);
        title.setGravity(Gravity.CENTER);

        TextView hint = new TextView(this);
        hint.setText(message + "\n\nПроверь, включён ли Tailscale и работает ли домашний ПК.");
        hint.setTextColor(Color.parseColor("#9AA4B2"));
        hint.setTextSize(13);
        hint.setGravity(Gravity.CENTER);
        hint.setPadding(0, pad / 2, 0, pad);

        final EditText field = new EditText(this);
        field.setText(url());
        field.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        field.setTextColor(Color.parseColor("#E6E9EF"));
        field.setSingleLine(true);

        Intent tailscale = getPackageManager().getLaunchIntentForPackage("com.tailscale.ipn");
        Button openTailscale = null;
        if (tailscale != null) {
            openTailscale = new Button(this);
            openTailscale.setText("Открыть Tailscale и вернуться");
            openTailscale.setOnClickListener(v -> {
                retryAfterTailscale = true;
                try {
                    startActivity(tailscale);
                } catch (ActivityNotFoundException error) {
                    retryAfterTailscale = false;
                    toast("Не удалось открыть Tailscale");
                }
            });
        }

        Button retry = new Button(this);
        retry.setText("Сохранить и открыть");
        retry.setOnClickListener(v -> {
            String value = field.getText().toString().trim();
            if (!value.isEmpty()) {
                getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, value).apply();
            }
            hideError();
            web.loadUrl(url());
        });

        Button update = new Button(this);
        update.setText("Проверить обновление");
        update.setOnClickListener(v -> new Updater(this, field.getText().toString().trim()).check(true));

        box.addView(title);
        box.addView(hint);
        box.addView(field);
        if (openTailscale != null) box.addView(openTailscale);
        box.addView(retry);
        box.addView(update);

        errorView = box;
        root.addView(errorView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void hideError() {
        if (errorView != null) {
            root.removeView(errorView);
            errorView = null;
        }
    }

    @Override
    public void onBackPressed() {
        // Кнопка «назад» ходит по вкладкам интерфейса, потому что они живут
        // в адресе. Выходим только с самого первого экрана.
        if (errorView == null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
