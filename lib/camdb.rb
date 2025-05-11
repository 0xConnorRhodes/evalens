require 'fzf'
require 'pry'

class CamDb
  def initialize
    available_manufacturers = Dir.glob('data/*.yml').map { |f| File.basename(f, '.yml') }
    @manufacturers = fzf(available_manufacturers, '-m')
    # TODO: data checks; verify that all cameras match meta/schema.yml; 
    # verify that the values of these keys, like form factor, matches form_factors 
    # (and maybe otehr things like boolean should be checked against the value in schema.yml)
  end
end