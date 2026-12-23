/// Environment configuration for different deployment flavors.
abstract class Environment {
  /// Hosted VoiceMock API behind nginx on this origin.
  static const String hosted = 'https://voicemock.sigl.com.cn';

  /// Development environment.
  static const String development = hosted;

  /// Staging environment.
  static const String staging = hosted;

  /// Production environment.
  static const String production = hosted;

  /// Companion-app key injected at build time. Never hardcode the live value.
  static const String clientApiKey = String.fromEnvironment('CLIENT_API_KEY');
}
