import cn.hutool.core.codec.Base64;
import cn.hutool.crypto.SmUtil;
import cn.hutool.crypto.asymmetric.KeyType;
import cn.hutool.crypto.asymmetric.SM2;
import cn.hutool.crypto.symmetric.SymmetricCrypto;
import cn.hutool.core.util.ZipUtil;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * 复刻 App 的请求体加密（与 com.yunzhi.tiyu.http.RetrofitService$ 一致）
 * 用法: java -cp "jars/*" YzCrypto <pubKeyBase64> <privateKeyBase64> <plainJson|-> [gzip]
 *   plainJson 传 "-" 时从 stdin 读取明文（绕开命令行参数长度上限，且明文不进进程参数表）
 * 输出: CONTENT=...  CIPHER=...  KEY=...
 */
public class YzCrypto {
    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            System.err.println("usage: YzCrypto <pubKeyBase64> <privateKeyBase64> <plainJson|-> [gzip]");
            System.exit(2);
        }
        String pub = args[0];
        String priv = args[1];
        String plain = "-".equals(args[2]) ? readStdin() : args[2];
        boolean gz = args.length > 3 && "gzip".equals(args[3]);

        SM2 sm2 = SmUtil.sm2(priv, pub);
        SymmetricCrypto sm4 = SmUtil.sm4();
        String content;
        if (gz) {
            content = sm4.encryptBase64(ZipUtil.gzip(plain.getBytes("UTF-8")));
        } else {
            content = sm4.encryptBase64(plain.getBytes(StandardCharsets.UTF_8));
        }
        String keyB64 = Base64.encode(sm4.getSecretKey().getEncoded());
        String cipher = sm2.encryptBase64(keyB64, KeyType.PublicKey);
        System.out.println("CONTENT=" + content);
        System.out.println("CIPHER=" + cipher);
        System.out.println("KEY=" + keyB64);
    }

    private static String readStdin() throws Exception {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        int n;
        InputStream in = System.in;
        while ((n = in.read(chunk)) > 0) {
            buf.write(chunk, 0, n);
        }
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }
}
