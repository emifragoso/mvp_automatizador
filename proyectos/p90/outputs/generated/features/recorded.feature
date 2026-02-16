Feature: p90

  Scenario: Replay recorded interactions
    Given I open "https://productos-financieros.bancoppel.com/tarjeta-de-credito-qa/bienvenida?simulation=true"
    When I click "Comenzar registro"
    When I click "No"
    When I click "Continuar"
    When I click "chevron_right
Next"
    When I click "chevron_right
Next"
    When I click "chevron_right
Next"
    When I click "Siguiente"
    When I click "input"
    When I type "emiliano" into "emiliano"
    When I click "conditions"
    When I type "conditions" into "conditions"
    When I click "privacy"
    When I type "privacy" into "privacy"
    When I click "Continuar"
    When I navigate to "https://productos-financieros.bancoppel.com/tarjeta-de-credito-qa/datos-personales"
    When I navigate to "https://productos-financieros.bancoppel.com/tarjeta-de-credito-qa/datos-personales/telefono"
