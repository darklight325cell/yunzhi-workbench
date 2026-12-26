# Keep BouncyCastle SM2/SM4 and Gson models intact if R8 is enabled later.
-keepattributes Signature,InnerClasses,EnclosingMethod
-keep class com.yunzhi.workbench.protocol.** { *; }
-keep class com.yunzhi.workbench.storage.** { *; }
-dontwarn org.bouncycastle.**
